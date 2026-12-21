"""Tenant-scoped pilot notification-preference registry backend (A338, stdlib only).

Audit of existing code before this module (2026-12-21):
- ``alerts.py`` drafts deterministic corridor email copy + ``EmailMessage``
  bytes only; it has no per-user/channel preferences, severity floor or
  quiet-hours logic and sends nothing.
- ``pilot_usage_alerts.py`` (A320) evaluates tenant usage-threshold alerts
  and dedupe/cooldown transitions; ``pilot_report_digest.py`` (A322) plans
  scheduled report-digest sections/timezones/report content; neither is a
  per-user notification preference registry.
- ``pilot_event_outbox.py`` (A306) and ``pilot_webhook_delivery.py`` (A310)
  are append-only delivery queues/attempt ledgers with injected transports;
  no existing module stores per-user email/webhook/in-app toggles, severity
  floor or quiet-hours windows/timezone labels. No existing file, route, CLI
  or sender is edited by this lane.

Public contract:
- ``PilotNotificationPreferenceStore(path, *, now=None)`` persists one
  preference record per ``(tenant_id, user_id)`` in private SQLite
  (``pilot_notification_preferences``; 0600 file via ``prepare_private_sqlite``;
  ``:memory:`` supported; injectable clock with explicit ``now`` overrides).
  Every operation requires a clean authenticated tenant_id and filters by it;
  same user ids in different tenants are independent, and foreign/missing
  records are indistinguishable (None on get, default evaluation when no own
  preference exists). ``set_preferences`` requires strict boolean toggles for
  email/webhook/in-app, allowlisted ``severity_floor`` in
  ``debug/info/warning/critical``, paired optional quiet-hours start/end
  (``HH:MM`` 24-hour, normalized; crossing midnight allowed; equal rejected),
  validated IANA timezone label (default ``UTC``), bounded secret-free actor,
  and monotonic ``revision``/UTC timestamps (created_at preserved on update).
  Invalid input never mutates existing records and errors are fixed static
  messages that never echo input/secrets/paths.
- ``get_preferences(tenant_id, user_id)`` returns the stored public record or
  None; ``list_preferences(tenant_id, *, limit, offset)`` lists own-tenant
  records ordered by user_id with clamped limits. ``quiet_hours_state(start,
  end, timezone_label, *, now)`` is a pure deterministic quiet-hours helper
  (start inclusive, end exclusive; crossing-midnight and same-day windows;
  valid IANA timezone formatting; active state + deterministic UTC
  ``deferred_until`` next local end) and uses only the injected/explicit clock.
- ``evaluate_notification(tenant_id, user_id, *, channel, severity, now=None)``
  returns a dry-run decision for one proposed notification: it applies opt-in
  defaults (all channels disabled, floor ``info``, no quiet window) when no
  preference exists, checks channel toggle, severity floor rank, and quiet
  hours in the stored timezone label; result includes ``eligible`` plus stable
  blocking ``reason`` precedence ``channel_disabled`` ->
  ``below_severity_floor`` -> ``quiet_hours`` (else None), channel/floor
  booleans, quiet-hours state/deferred_until, evaluated_at, configured/revision
  metadata, ``sending_performed=False`` and ``external_calls=0``. Nothing is
  sent, queued, emailed, webhooked or externally called; a future sender lane
  must consume this decision explicitly after its own approval checks.

Synthetic local SQLite fixtures only. ``NOT YET READY FOR PILOTS`` retained.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
import math
from pathlib import Path
import re
import sqlite3
import threading
import time as _time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .tenant_auth import prepare_private_sqlite

TABLE = 'pilot_notification_preferences'
CHANNELS = ('email', 'webhook', 'in_app')
SEVERITY_LEVELS = ('debug', 'info', 'warning', 'critical')
DEFAULT_SEVERITY_FLOOR = 'info'
DEFAULT_TIMEZONE_LABEL = 'UTC'
MAX_TENANT_ID_LENGTH = 200
MAX_USER_ID_LENGTH = 128
MAX_ACTOR_CHARS = 254
MAX_TIMEZONE_LABEL_LENGTH = 64
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_OFFSET = 100_000

_USER_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.@:+-]{0,127}$')
_TIME_LABEL_RE = re.compile(r'^([01]?[0-9]|2[0-3]):([0-5][0-9])$')
_TIMEZONE_RE = re.compile(r'^[A-Za-z0-9_+./-]{1,64}$')
_DATE_ONLY_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|private[_-]?key)\s*[:=])|'
    r'^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|'
    r'pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$[0-9a-f]+'
)
_SEVERITY_RANK = {name: index for index, name in enumerate(SEVERITY_LEVELS)}

_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    email_enabled INTEGER NOT NULL CHECK(email_enabled IN (0,1)),
    webhook_enabled INTEGER NOT NULL CHECK(webhook_enabled IN (0,1)),
    in_app_enabled INTEGER NOT NULL CHECK(in_app_enabled IN (0,1)),
    severity_floor TEXT NOT NULL CHECK(severity_floor IN ('debug','info','warning','critical')),
    quiet_hours_start TEXT,
    quiet_hours_end TEXT,
    quiet_hours_timezone TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY(tenant_id, user_id)
);
"""


class NotificationPreferenceError(ValueError):
    """Fixed, secret-free notification preference error base."""

    status = 400
    code = 'notification_preference_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class NotificationPreferenceValidationError(NotificationPreferenceError):
    status = 422
    code = 'notification_preference_validation_error'


class NotificationPreferenceStorageError(NotificationPreferenceError):
    status = 503
    code = 'notification_preference_storage_unavailable'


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
        raise NotificationPreferenceValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_user_id(user_id):
    if not isinstance(user_id, str):
        raise NotificationPreferenceValidationError('User id is invalid')
    if _has_control(user_id) or user_id != user_id.strip():
        raise NotificationPreferenceValidationError('User id is invalid')
    if (
        not user_id
        or len(user_id) > MAX_USER_ID_LENGTH
        or _USER_ID_RE.fullmatch(user_id) is None
    ):
        raise NotificationPreferenceValidationError('User id is invalid')
    return user_id


def _clean_actor(actor):
    if not isinstance(actor, str) or not actor.strip():
        raise NotificationPreferenceValidationError('Actor is required')
    cleaned = actor.strip()
    if len(cleaned) > MAX_ACTOR_CHARS or _has_control(cleaned) or _SECRET_TEXT.search(cleaned):
        raise NotificationPreferenceValidationError('Actor is invalid')
    return cleaned


def _clean_bool(value, label):
    if type(value) is not bool:
        raise NotificationPreferenceValidationError(f'{label} must be true or false')
    return value


def _clean_severity(severity, label='severity'):
    if not isinstance(severity, str) or severity not in SEVERITY_LEVELS:
        raise NotificationPreferenceValidationError(
            f'{label} must be debug, info, warning or critical')
    return severity


def _clean_time_label(value, label):
    if not isinstance(value, str):
        raise NotificationPreferenceValidationError(
            f'{label} must use HH:MM 24-hour format')
    if _has_control(value):
        raise NotificationPreferenceValidationError(
            f'{label} must use HH:MM 24-hour format')
    cleaned = value.strip()
    match = _TIME_LABEL_RE.fullmatch(cleaned)
    if match is None:
        raise NotificationPreferenceValidationError(
            f'{label} must use HH:MM 24-hour format')
    return f'{int(match.group(1)):02d}:{match.group(2)}'


def _clean_timezone_label(label):
    if label is None:
        return DEFAULT_TIMEZONE_LABEL
    if not isinstance(label, str):
        raise NotificationPreferenceValidationError(
            'quiet_hours_timezone must be a valid IANA timezone label')
    if _has_control(label):
        raise NotificationPreferenceValidationError(
            'quiet_hours_timezone must be a valid IANA timezone label')
    cleaned = label.strip()
    if (
        not cleaned
        or len(cleaned) > MAX_TIMEZONE_LABEL_LENGTH
        or _TIMEZONE_RE.fullmatch(cleaned) is None
    ):
        raise NotificationPreferenceValidationError(
            'quiet_hours_timezone must be a valid IANA timezone label')
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise NotificationPreferenceValidationError(
            'quiet_hours_timezone must be a valid IANA timezone label') from None
    return cleaned


def _coerce_datetime(value, message):
    if isinstance(value, bool) or value is None:
        raise NotificationPreferenceValidationError(message)
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise NotificationPreferenceValidationError(message)
        try:
            return value.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            raise NotificationPreferenceValidationError(message) from None
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise NotificationPreferenceValidationError(message)
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise NotificationPreferenceValidationError(message) from None
    if isinstance(value, str):
        if _has_control(value):
            raise NotificationPreferenceValidationError(message)
        cleaned = value.strip()
        if not cleaned or len(cleaned) > 64:
            raise NotificationPreferenceValidationError(message)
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
            raise NotificationPreferenceValidationError(message) from None
    raise NotificationPreferenceValidationError(message)


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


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


def quiet_hours_state(quiet_hours_start, quiet_hours_end, timezone_label, *,
                      now):
    """Pure deterministic quiet-hours evaluation using an injected clock.

    Window is local-time ``[start, end)``; start > end crosses midnight;
    start == end is rejected; missing start+end disables the window. Returns
    active flag, timezone label, local time, bounds and deterministic UTC
    ``deferred_until`` (next local end when active, else None).
    """
    current = _coerce_datetime(
        now, 'Notification preference date/clock is invalid')
    tz_label = _clean_timezone_label(timezone_label)
    if (quiet_hours_start is None) != (quiet_hours_end is None):
        raise NotificationPreferenceValidationError(
            'quiet hours start and end must be given together')
    if quiet_hours_start is None:
        local_dt = current.astimezone(ZoneInfo(tz_label))
        return {
            'active': False,
            'timezone': tz_label,
            'start': None,
            'end': None,
            'local_time': local_dt.strftime('%H:%M'),
            'deferred_until': None,
        }
    start_label = _clean_time_label(quiet_hours_start, 'quiet_hours_start')
    end_label = _clean_time_label(quiet_hours_end, 'quiet_hours_end')
    if start_label == end_label:
        raise NotificationPreferenceValidationError(
            'quiet hours start and end must differ')
    start_time = time.fromisoformat(start_label)
    end_time = time.fromisoformat(end_label)
    zone = ZoneInfo(tz_label)
    local_dt = current.astimezone(zone)
    local_time = local_dt.timetz().replace(tzinfo=None, second=0, microsecond=0)
    if start_label < end_label:
        active = start_time <= local_time < end_time
        if active:
            next_local_end = datetime.combine(
                local_dt.date(), end_time, tzinfo=zone)
        else:
            next_local_end = None
    else:
        active = local_time >= start_time or local_time < end_time
        if active:
            if local_time >= start_time:
                end_date = local_dt.date() + timedelta(days=1)
            else:
                end_date = local_dt.date()
            next_local_end = datetime.combine(end_date, end_time, tzinfo=zone)
        else:
            next_local_end = None
    return {
        'active': bool(active),
        'timezone': tz_label,
        'start': start_label,
        'end': end_label,
        'local_time': local_dt.strftime('%H:%M'),
        'deferred_until': (
            _iso(next_local_end.astimezone(timezone.utc))
            if next_local_end is not None else None),
    }


def _public(row):
    return {
        'tenant_id': row['tenant_id'],
        'user_id': row['user_id'],
        'channels': {
            'email': bool(row['email_enabled']),
            'webhook': bool(row['webhook_enabled']),
            'in_app': bool(row['in_app_enabled']),
        },
        'email_enabled': bool(row['email_enabled']),
        'webhook_enabled': bool(row['webhook_enabled']),
        'in_app_enabled': bool(row['in_app_enabled']),
        'severity_floor': row['severity_floor'],
        'quiet_hours': {
            'start': row['quiet_hours_start'],
            'end': row['quiet_hours_end'],
            'timezone': row['quiet_hours_timezone'],
        },
        'quiet_hours_start': row['quiet_hours_start'],
        'quiet_hours_end': row['quiet_hours_end'],
        'quiet_hours_timezone': row['quiet_hours_timezone'],
        'updated_by': row['updated_by'],
        'revision': int(row['revision']),
        'created_at': _iso_epoch(row['created_at']),
        'updated_at': _iso_epoch(row['updated_at']),
    }


class PilotNotificationPreferenceStore:
    """Tenant-scoped per-user notification preference store and dry-run planner."""

    def __init__(self, path, *, now=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = _time.time if now is None else now
        if not callable(self._now):
            raise NotificationPreferenceValidationError('now must be callable')
        self._lock = threading.RLock()
        self._closed = False
        try:
            if not self._memory:
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                str(path) if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            self._db.executescript(_SCHEMA_SQL)
            self._db.commit()
        except (OSError, sqlite3.Error):
            raise NotificationPreferenceStorageError(
                'Notification preference storage unavailable') from None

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

    def _require_open_locked(self):
        if self._closed:
            raise NotificationPreferenceStorageError(
                'Notification preference storage unavailable')

    def _timestamp(self, now=None):
        if now is None:
            try:
                value = self._now()
            except Exception:
                raise NotificationPreferenceValidationError(
                    'Notification preference clock is invalid') from None
        else:
            value = now
        return _coerce_datetime(
            value, 'Notification preference date/clock is invalid')

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    def set_preferences(self, tenant_id, user_id, *, email_enabled,
                        webhook_enabled, in_app_enabled, actor,
                        severity_floor=DEFAULT_SEVERITY_FLOOR,
                        quiet_hours_start=None, quiet_hours_end=None,
                        quiet_hours_timezone=DEFAULT_TIMEZONE_LABEL, now=None):
        """Create/update one own-tenant user's notification preferences."""
        tenant_id = _clean_tenant_id(tenant_id)
        user_id = _clean_user_id(user_id)
        email_enabled = _clean_bool(email_enabled, 'email_enabled')
        webhook_enabled = _clean_bool(webhook_enabled, 'webhook_enabled')
        in_app_enabled = _clean_bool(in_app_enabled, 'in_app_enabled')
        actor = _clean_actor(actor)
        severity_floor = _clean_severity(severity_floor, 'severity_floor')
        timezone_label = _clean_timezone_label(quiet_hours_timezone)
        if (quiet_hours_start is None) != (quiet_hours_end is None):
            raise NotificationPreferenceValidationError(
                'quiet hours start and end must be given together')
        if quiet_hours_start is None:
            quiet_start = None
            quiet_end = None
        else:
            quiet_start = _clean_time_label(
                quiet_hours_start, 'quiet_hours_start')
            quiet_end = _clean_time_label(quiet_hours_end, 'quiet_hours_end')
            if quiet_start == quiet_end:
                raise NotificationPreferenceValidationError(
                    'quiet hours start and end must differ')
        current_dt = self._timestamp(now)
        current = current_dt.timestamp()
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._db.execute(
                    f'SELECT * FROM {TABLE} WHERE tenant_id=? AND user_id=?',
                    (tenant_id, user_id)).fetchone()
                if existing is None:
                    revision = 1
                    created_at = current
                    self._db.execute(
                        f'INSERT INTO {TABLE}'
                        '(tenant_id,user_id,email_enabled,webhook_enabled,'
                        ' in_app_enabled,severity_floor,quiet_hours_start,'
                        ' quiet_hours_end,quiet_hours_timezone,updated_by,'
                        ' revision,created_at,updated_at)'
                        ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        (tenant_id, user_id, 1 if email_enabled else 0,
                         1 if webhook_enabled else 0,
                         1 if in_app_enabled else 0, severity_floor,
                         quiet_start, quiet_end, timezone_label, actor,
                         revision, created_at, current))
                else:
                    revision = int(existing['revision']) + 1
                    created_at = float(existing['created_at'])
                    self._db.execute(
                        f'UPDATE {TABLE} SET email_enabled=?, webhook_enabled=?,'
                        ' in_app_enabled=?, severity_floor=?,'
                        ' quiet_hours_start=?, quiet_hours_end=?,'
                        ' quiet_hours_timezone=?, updated_by=?, revision=?,'
                        ' updated_at=? WHERE tenant_id=? AND user_id=?',
                        (1 if email_enabled else 0,
                         1 if webhook_enabled else 0,
                         1 if in_app_enabled else 0, severity_floor,
                         quiet_start, quiet_end, timezone_label, actor,
                         revision, current, tenant_id, user_id))
                self._db.commit()
            except NotificationPreferenceError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise NotificationPreferenceStorageError(
                    'Notification preference storage unavailable') from None
            row = self._db.execute(
                f'SELECT * FROM {TABLE} WHERE tenant_id=? AND user_id=?',
                (tenant_id, user_id)).fetchone()
        return _public(row)

    def get_preferences(self, tenant_id, user_id):
        tenant_id = _clean_tenant_id(tenant_id)
        user_id = _clean_user_id(user_id)
        with self._lock:
            self._require_open_locked()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {TABLE} WHERE tenant_id=? AND user_id=?',
                    (tenant_id, user_id)).fetchone()
            except sqlite3.Error:
                raise NotificationPreferenceStorageError(
                    'Notification preference storage unavailable') from None
        return _public(row) if row is not None else None

    def list_preferences(self, tenant_id, *, limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        limit = _clamp_limit(limit)
        offset = _clamp_offset(offset)
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(
                    f'SELECT * FROM {TABLE} WHERE tenant_id=?'
                    ' ORDER BY user_id ASC LIMIT ? OFFSET ?',
                    (tenant_id, limit, offset)).fetchall()
            except sqlite3.Error:
                raise NotificationPreferenceStorageError(
                    'Notification preference storage unavailable') from None
        return [_public(row) for row in rows]

    def evaluate_notification(self, tenant_id, user_id, *, channel, severity,
                              now=None):
        """Return deterministic dry-run notification decision (never sends)."""
        tenant_id = _clean_tenant_id(tenant_id)
        user_id = _clean_user_id(user_id)
        if not isinstance(channel, str) or channel not in CHANNELS:
            raise NotificationPreferenceValidationError(
                'channel must be email, webhook or in_app')
        severity = _clean_severity(severity)
        current_dt = self._timestamp(now)
        with self._lock:
            self._require_open_locked()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {TABLE} WHERE tenant_id=? AND user_id=?',
                    (tenant_id, user_id)).fetchone()
            except sqlite3.Error:
                raise NotificationPreferenceStorageError(
                    'Notification preference storage unavailable') from None
        if row is None:
            channel_enabled = False
            severity_floor = DEFAULT_SEVERITY_FLOOR
            quiet_start = None
            quiet_end = None
            quiet_timezone = DEFAULT_TIMEZONE_LABEL
            configured = False
            revision = None
            updated_by = None
            updated_at = None
        else:
            channel_enabled = bool(row[channel + '_enabled'])
            severity_floor = row['severity_floor']
            quiet_start = row['quiet_hours_start']
            quiet_end = row['quiet_hours_end']
            quiet_timezone = row['quiet_hours_timezone']
            configured = True
            revision = int(row['revision'])
            updated_by = row['updated_by']
            updated_at = _iso_epoch(row['updated_at'])
        quiet = quiet_hours_state(
            quiet_start, quiet_end, quiet_timezone, now=current_dt)
        meets_floor = (
            _SEVERITY_RANK[severity] >= _SEVERITY_RANK[severity_floor])
        if not channel_enabled:
            eligible = False
            reason = 'channel_disabled'
        elif not meets_floor:
            eligible = False
            reason = 'below_severity_floor'
        elif quiet['active']:
            eligible = False
            reason = 'quiet_hours'
        else:
            eligible = True
            reason = None
        return {
            'tenant_id': tenant_id,
            'user_id': user_id,
            'configured': configured,
            'channel': channel,
            'severity': severity,
            'channel_enabled': bool(channel_enabled),
            'severity_floor': severity_floor,
            'meets_severity_floor': bool(meets_floor),
            'quiet_hours': {
                'start': quiet['start'],
                'end': quiet['end'],
                'timezone': quiet['timezone'],
            },
            'quiet_hours_active': bool(quiet['active']),
            'quiet_hours_local_time': quiet['local_time'],
            'deferred_until': quiet['deferred_until'],
            'eligible': eligible,
            'reason': reason,
            'evaluated_at': _iso(current_dt),
            'revision': revision,
            'updated_by': updated_by,
            'updated_at': updated_at,
            'sending_performed': False,
            'external_calls': 0,
        }

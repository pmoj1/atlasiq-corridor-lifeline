"""Tenant-scoped pilot hot work permit registry backend (A409, stdlib only).

Audit of related pilot modules before adding this module (2026-12-22):
- ``pilot_permits.py`` (A373) stores general permit label records with
  issued/expiry dates and active/suspended/expired/revoked lifecycle; it has
  no hot-work permit/work-type labels, requested/approved/active/closed/
  expired-style status labels, caller-supplied valid-from/valid-to labels,
  per-record warning-day windows or site/type/status expiry rollups.
- ``pilot_tyre_records.py`` (A403), ``pilot_vibration_monitoring.py``
  (A402) and ``pilot_noise_monitoring.py`` (A400) store caller-supplied
  equipment/reading records with thresholds, alerts and rollups; none stores
  hot work permit labels/dates/status or permit expiry queries.
  ``pilot_inspections.py`` (A367) stores asset inspections; none is a hot
  work permit registry and no capability is duplicated or edited.

Honesty boundary: records are **caller-supplied labels and date labels only**.
This module never contacts a permit authority, safety system, site office,
work crew, sensor, telematics or external service, performs no approval and
makes no external calls. It never claims a real permit, authorisation or
approval, regulatory compliance, legal permission or a live permit system.
Every public record carries ``caller_supplied_only=True``,
``live_permit_system_integration=False``, ``permit_verified=False``,
``regulatory_compliance_claimed=False``, the fixed
``caller_supplied_notice`` and ``external_calls=0``. All labels are bounded
secret/PII-free strings; no personal/customer/contact/price/cost/currency/
free-text/secret columns exist. Synthetic tests only. **NOT YET READY FOR
PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``HOT_WORK_PERMITS_TABLE='pilot_hot_work_permits'``,
  ``HOT_WORK_EVENTS_TABLE='pilot_hot_work_permit_events'``,
  ``PERMIT_ID_PREFIX='hwp_'``, ``PERMIT_ID_PATTERN=r'^hwp_[0-9a-f]{24}$'``,
  ``PERMIT_STATUSES=('requested','approved','active','closed','expired')``,
  ``EXPIRY_STATES=('normal','expiring_soon','expired')``,
  ``EVENT_ACTIONS=('created','expiry_flagged')``,
  ``GROUP_BYS=('site','type','status')``, ``DEFAULT_WARNING_DAYS=30``,
  ``MAX_WARNING_DAYS=3650``,
  ``DEFAULT_MAX_PERMITS_PER_TENANT=5000`` /
  ``HARD_MAX_PERMITS_PER_TENANT=10000``, label/list bounds,
  ``CALLER_SUPPLIED_NOTICE``, ``REDACTED='[REDACTED]'``.
- ``PilotHotWorkPermitRegistry(path, *, now=None, id_generator=None,
  max_permits_per_tenant=5000)`` (aliases ``HotWorkPermitRegistry``,
  ``PilotHotWorkPermitStore``, ``HotWorkPermitStore``) persists tables
  ``pilot_hot_work_permits`` and append-only ``pilot_hot_work_permit_events``
  in private SQLite via ``prepare_private_sqlite`` (0600 file / 0700
  directory; ``:memory:``; context manager; idempotent close; blank/invalid/
  directory/symlink paths rejected; closed stores refuse work). Callers may
  pass an isolated test path or the existing private ``pilot.sqlite3`` path
  for future wiring so existing backup/restore sets include both tables
  without a new database file. Permit ids default ``hwp_<24 lowercase hex>``
  or optional ``id_generator(prefix)`` with bounded collision retry; explicit
  optional ``permit_id`` must match the same pattern. Identity is scoped by
  ``(tenant_id, permit_id)``; same ids/labels may exist independently in
  another tenant. Records are immutable and retained: no update/delete method
  exists; schema has no price, cost, currency, customer, contact, email,
  phone, address, person/name, secret, token, password, notes, authority/feed
  or live-sensor columns.
- ``create_permit(tenant_id, *, permit_label, site_label, work_type_label,
  status_label, valid_from, valid_to, warning_days=30, actor=None, at=None,
  permit_id=None, **extra)`` validates clean bounded tenant; non-empty
  bounded UTF-8/control-free secret/PII-free labels for permit, site and work
  type (trimmed display, NFKC/whitespace/casefold keys for filters/rollups);
  status label in ``PERMIT_STATUSES``; strict calendar date labels
  ``valid_from``/``valid_to`` (date or YYYY-MM-DD string; no datetime;
  ``valid_to >= valid_from``); integer ``warning_days`` 0..3650 (bools
  rejected); actor (default ``system``; secret-like text stored
  ``[REDACTED]``); injected clock or explicit aware ``at``. Extra keyword
  fields (authority/fee/price/customer/contact/email/phone/address/secret/
  token/sensor_id/device/etc.) are rejected fixed ``'Unsupported fields are
  not accepted'``. Deterministic expiry flags compare the injected/clock UTC
  calendar date to ``valid_to``: ``days_until_expiry = valid_to - today``;
  ``is_expired`` when days < 0; ``is_expiring_soon`` when 0 <= days <=
  ``warning_days``; else normal. Exact valid_to day is not expired and can be
  expiring_soon; the next UTC date is expired. Creates one immutable record
  with UTC created metadata, per-tenant count cap, duplicate explicit id
  conflict ``'Hot work permit already exists'``, and appends a ``created``
  event atomically plus an ``expiry_flagged`` event when expiry_state is not
  normal; failures write neither record nor events.
- Public record keys: ``permit_id``, ``tenant_id``, ``permit_label``,
  ``site_label``, ``work_type_label``, ``status_label``, ``is_requested``,
  ``is_approved``, ``is_active``, ``is_closed``, ``is_status_expired``,
  ``valid_from``, ``valid_to``, ``warning_days``, ``expiry_state``,
  ``is_normal``, ``is_expiring_soon``, ``is_expired``, ``expiry_flagged``,
  ``days_until_expiry``, ``evaluated_at``, ``created_at``, ``created_by``,
  ``record_source='caller_supplied_synthetic'``, ``caller_supplied_only=True``,
  ``live_permit_system_integration=False``, ``permit_verified=False``,
  ``regulatory_compliance_claimed=False``, fixed ``caller_supplied_notice``
  and ``external_calls=0``.
- Reads: ``get_permit(tenant_id, permit_id, *, at=None)`` returns own-tenant
  public record evaluated at clock/``at`` or None for missing/foreign ids.
  ``list_permits(tenant_id, *, status_label=None, site_label=None,
  work_type_label=None, permit_label=None, expiry_state=None, limit=200,
  offset=0, at=None)`` returns ``{'items','count'}`` ordered deterministically
  ``valid_to ASC, permit_id ASC`` with validated filters and strict bounded
  pagination. ``expiring_soon(tenant_id, *, include_closed=False, limit=200,
  offset=0, at=None)`` (alias ``list_expiring``) lists own-tenant records in
  expiring_soon state (excluding status_label ``closed`` unless
  ``include_closed=True``); ``expired_permits(tenant_id, *,
  include_closed=False, limit=200, offset=0, at=None)`` (alias
  ``list_expired``) lists own-tenant records in expired state with the same
  closed-exclusion rule. ``expiry_report(tenant_id, *, include_closed=False,
  at=None)`` returns deterministic counts and flagged items for one as-of
  instant: ``tenant_id``, ``as_of_date``, ``checked_at``,
  ``include_closed``, ``considered_count``, ``normal_count``,
  ``expiring_soon_count``, ``expired_count``, ``items`` and ``count``.
- Rollups: ``rollup_permits(tenant_id, *, group_by='site', status_label=None,
  site_label=None, work_type_label=None, permit_label=None,
  expiry_state=None, at=None)`` validates ``group_by`` in
  ``site``/``type``/``status``, applies optional filters at one instant, and
  groups own-tenant records by normalized key (display label from earliest
  created/id record in the group) into sorted groups with ``group_key``,
  ``label``, ``permit_count``, ``normal_count``, ``expiring_soon_count``,
  ``expired_count``, ``requested_count``, ``approved_count``,
  ``active_count``, ``closed_count`` and ``status_expired_count`` plus
  overall totals ``tenant_id``, ``group_by``, ``groups``, ``group_count``,
  ``total_permits`` and the same count fields. Convenience wrappers
  ``site_rollup``, ``type_rollup`` and ``status_rollup`` delegate to the same
  computation.
- Audit history: ``list_history(tenant_id, permit_id=None, *, action=None,
  limit=200, offset=0)`` (aliases ``list_audit``/``list_events``/
  ``permit_history``) returns chronological own-tenant append-only event rows
  with fixed keys ``event_id``, ``tenant_id``, ``permit_id``, ``action``,
  ``actor``, ``at``, ``detail`` (safe structural created/expiry detail only;
  no secrets/raw input echo). SQLite triggers reject record DELETE/UPDATE and
  event UPDATE/DELETE.
- All validation/secret/PII/notfound/conflict/limit/storage/clock/id-
  generator errors are fixed secret-free messages with status/code attributes
  and never echo raw inputs, labels, dates, ids or paths.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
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

HOT_WORK_PERMITS_TABLE = 'pilot_hot_work_permits'
HOT_WORK_EVENTS_TABLE = 'pilot_hot_work_permit_events'
PERMIT_ID_PREFIX = 'hwp_'
PERMIT_ID_PATTERN = r'^hwp_[0-9a-f]{24}$'
PERMIT_STATUSES = ('requested', 'approved', 'active', 'closed', 'expired')
EXPIRY_STATES = ('normal', 'expiring_soon', 'expired')
EVENT_ACTIONS = ('created', 'expiry_flagged')
GROUP_BYS = ('site', 'type', 'status')
DEFAULT_WARNING_DAYS = 30
MAX_WARNING_DAYS = 3650
DEFAULT_MAX_PERMITS_PER_TENANT = 5000
HARD_MAX_PERMITS_PER_TENANT = 10000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
CALLER_SUPPLIED_NOTICE = (
    'Caller-supplied hot work permit labels and date labels only; not a real '
    'permit, authorisation or approval, not authority/compliance/regulatory '
    'evidence, and not a live permit system or alerting service.'
)
_PERMIT_ID_RE = re.compile(PERMIT_ID_PATTERN)
_DATE_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:'
    r'\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|access[_-]?key|'
    r'session|csrf|otp|bearer|signature)\s*[:=]'
    r'|^\s*bearer\s+\S+'
    r'|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)='
    r'|pbkdf2_sha256\$[0-9]+\$'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
    r')')
_PII_TEXT = re.compile(
    r'(?:[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'
    r'|\+?\d[\d\s().-]{7,}\d'
    r'|\b\d{9,}\b)')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_hot_work_permits (
    tenant_id TEXT NOT NULL,
    permit_id TEXT NOT NULL,
    permit_label TEXT NOT NULL,
    permit_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    work_type_label TEXT NOT NULL,
    work_type_key TEXT NOT NULL,
    status_label TEXT NOT NULL CHECK(status_label IN (
        'requested','approved','active','closed','expired')),
    valid_from TEXT NOT NULL,
    valid_to TEXT NOT NULL,
    warning_days INTEGER NOT NULL CHECK(warning_days >= 0 AND warning_days <= 3650),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, permit_id),
    CHECK(valid_to >= valid_from)
);
CREATE INDEX IF NOT EXISTS idx_pilot_hot_work_permits_tenant_valid
    ON pilot_hot_work_permits(tenant_id, valid_to ASC, permit_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_hot_work_permits_tenant_filters
    ON pilot_hot_work_permits(
        tenant_id, site_key, work_type_key, status_label);
CREATE TABLE IF NOT EXISTS pilot_hot_work_permit_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    permit_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','expiry_flagged')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_hot_work_permit_events_tenant
    ON pilot_hot_work_permit_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_hot_work_permits_no_delete
    BEFORE DELETE ON pilot_hot_work_permits
    BEGIN SELECT RAISE(ABORT, 'pilot hot work permits are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_hot_work_permits_no_update
    BEFORE UPDATE ON pilot_hot_work_permits
    BEGIN SELECT RAISE(ABORT, 'pilot hot work permits are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_hot_work_events_no_update
    BEFORE UPDATE ON pilot_hot_work_permit_events
    BEGIN SELECT RAISE(ABORT, 'pilot hot work permit events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_hot_work_events_no_delete
    BEFORE DELETE ON pilot_hot_work_permit_events
    BEGIN SELECT RAISE(ABORT, 'pilot hot work permit events are append-only'); END;
"""


class HotWorkPermitError(ValueError):
    """Fixed, secret-free hot work permit error base."""

    status = 400
    code = 'hot_work_permit_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class HotWorkPermitValidationError(HotWorkPermitError):
    status = 422
    code = 'hot_work_permit_validation_error'


class HotWorkPermitSecretError(HotWorkPermitValidationError):
    code = 'hot_work_permit_secret_error'


class HotWorkPermitPIIError(HotWorkPermitValidationError):
    code = 'hot_work_permit_pii_error'


class HotWorkPermitNotFoundError(HotWorkPermitError):
    status = 404
    code = 'hot_work_permit_not_found'


class HotWorkPermitConflictError(HotWorkPermitError):
    status = 409
    code = 'hot_work_permit_conflict'


class HotWorkPermitLimitError(HotWorkPermitError):
    status = 409
    code = 'hot_work_permit_limit_reached'


class HotWorkPermitStorageError(HotWorkPermitError):
    status = 503
    code = 'hot_work_permit_storage_unavailable'


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _clean_tenant_id(tenant_id):
    if (not isinstance(tenant_id, str) or not tenant_id
            or len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise HotWorkPermitValidationError(
            'A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise HotWorkPermitSecretError(
            'tenant_id must not contain secret-like values')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise HotWorkPermitValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise HotWorkPermitValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise HotWorkPermitValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise HotWorkPermitValidationError(
            f'{label} must be at most {max_chars} characters')
    if _SECRET_TEXT.search(cleaned):
        raise HotWorkPermitSecretError(
            label + ' must not contain secret-like values')
    if _PII_TEXT.search(cleaned):
        raise HotWorkPermitPIIError(label + ' must not contain personal data')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > max_chars:
        raise HotWorkPermitValidationError(label + ' is invalid')
    return cleaned, key


def _clean_permit_id(value):
    if not isinstance(value, str) or _PERMIT_ID_RE.fullmatch(value) is None:
        raise HotWorkPermitValidationError('permit_id is invalid')
    return value


def _clean_status_label(value):
    if value not in PERMIT_STATUSES:
        raise HotWorkPermitValidationError(
            'status_label must be one of: ' + ', '.join(PERMIT_STATUSES))
    return value


def _clean_expiry_state(value):
    if value not in EXPIRY_STATES:
        raise HotWorkPermitValidationError(
            'expiry_state must be one of: ' + ', '.join(EXPIRY_STATES))
    return value


def _clean_group_by(value):
    if not isinstance(value, str) or value not in GROUP_BYS:
        raise HotWorkPermitValidationError(
            'group_by must be one of: ' + ', '.join(GROUP_BYS))
    return value


def _clean_warning_days(value):
    if (type(value) is not int or value < 0
            or value > MAX_WARNING_DAYS):
        raise HotWorkPermitValidationError(
            f'warning_days must be an integer from 0 to {MAX_WARNING_DAYS}')
    return value


def _clean_date(value, label):
    message = f'{label} must be a valid YYYY-MM-DD date'
    if isinstance(value, datetime):
        raise HotWorkPermitValidationError(message)
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        raise HotWorkPermitValidationError(message)
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        raise HotWorkPermitValidationError(message) from None
    return parsed.isoformat()


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise HotWorkPermitValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise HotWorkPermitValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise HotWorkPermitValidationError('actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise HotWorkPermitValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise HotWorkPermitValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise HotWorkPermitValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise HotWorkPermitValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise HotWorkPermitValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise HotWorkPermitValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise HotWorkPermitValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise HotWorkPermitValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise HotWorkPermitValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _expiry_flags(valid_to_text, warning_days, instant):
    valid_to = date.fromisoformat(valid_to_text)
    days = (valid_to - instant.date()).days
    flagged_warning = 0 <= days <= warning_days
    expired = days < 0
    if expired:
        state = 'expired'
    elif flagged_warning:
        state = 'expiring_soon'
    else:
        state = 'normal'
    return {
        'expiry_state': state,
        'is_normal': state == 'normal',
        'is_expiring_soon': state == 'expiring_soon',
        'is_expired': expired,
        'expiry_flagged': state != 'normal',
        'days_until_expiry': days,
    }


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotHotWorkPermitRegistry:
    """Private SQLite-backed tenant hot work permit records and expiry views."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_permits_per_tenant=DEFAULT_MAX_PERMITS_PER_TENANT):
        if now is not None and not callable(now):
            raise HotWorkPermitValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise HotWorkPermitValidationError('id_generator must be callable')
        if (type(max_permits_per_tenant) is not int
                or not 1 <= max_permits_per_tenant
                <= HARD_MAX_PERMITS_PER_TENANT):
            raise HotWorkPermitValidationError(
                'max_permits_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_PERMITS_PER_TENANT}')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_permits_per_tenant = max_permits_per_tenant
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            self.path = Path(path)
            self._memory = str(path) == ':memory:'
            if not self._memory:
                if (not str(path).strip() or self.path.is_symlink()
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
            except sqlite3.Error:
                pass
            self._db = None
            self._closed = True
            raise HotWorkPermitStorageError(
                'Hot work permit registry storage unavailable') from None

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
            raise HotWorkPermitStorageError(
                'Hot work permit registry storage unavailable')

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
            raise HotWorkPermitValidationError(
                'Hot work permit registry clock is invalid') from None
        try:
            return _coerce_instant(raw, 'Hot work permit registry clock')
        except HotWorkPermitValidationError:
            raise HotWorkPermitValidationError(
                'Hot work permit registry clock is invalid') from None

    def _resolve_instant(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(at, 'at')

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = PERMIT_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(PERMIT_ID_PREFIX)
                except Exception:
                    raise HotWorkPermitValidationError(
                        'Hot work permit id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _PERMIT_ID_RE.fullmatch(candidate) is None):
                    raise HotWorkPermitValidationError(
                        'Hot work permit id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {HOT_WORK_PERMITS_TABLE}'
                ' WHERE tenant_id=? AND permit_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise HotWorkPermitStorageError('Could not allocate hot work permit id')

    def _fetch_locked(self, tenant_id, permit_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {HOT_WORK_PERMITS_TABLE}'
                ' WHERE tenant_id=? AND permit_id=?',
                (tenant_id, permit_id)).fetchone()
        except sqlite3.Error:
            raise HotWorkPermitStorageError(
                'Hot work permit registry storage unavailable') from None

    @staticmethod
    def _public(row, instant):
        try:
            flags = _expiry_flags(
                row['valid_to'], row['warning_days'], instant)
        except (ValueError, TypeError):
            raise HotWorkPermitStorageError(
                'Hot work permit registry storage unavailable') from None
        status = row['status_label']
        return {
            'permit_id': row['permit_id'],
            'tenant_id': row['tenant_id'],
            'permit_label': row['permit_label'],
            'site_label': row['site_label'],
            'work_type_label': row['work_type_label'],
            'status_label': status,
            'is_requested': status == 'requested',
            'is_approved': status == 'approved',
            'is_active': status == 'active',
            'is_closed': status == 'closed',
            'is_status_expired': status == 'expired',
            'valid_from': row['valid_from'],
            'valid_to': row['valid_to'],
            'warning_days': row['warning_days'],
            'expiry_state': flags['expiry_state'],
            'is_normal': flags['is_normal'],
            'is_expiring_soon': flags['is_expiring_soon'],
            'is_expired': flags['is_expired'],
            'expiry_flagged': flags['expiry_flagged'],
            'days_until_expiry': flags['days_until_expiry'],
            'evaluated_at': _iso(instant),
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'record_source': 'caller_supplied_synthetic',
            'caller_supplied_only': True,
            'live_permit_system_integration': False,
            'permit_verified': False,
            'regulatory_compliance_claimed': False,
            'caller_supplied_notice': CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise HotWorkPermitStorageError(
                'Hot work permit registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise HotWorkPermitStorageError(
                'Hot work permit registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'permit_id': row['permit_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, permit_id, action, actor, at,
                             detail):
        try:
            self._db.execute(
                f'INSERT INTO {HOT_WORK_EVENTS_TABLE}'
                '(tenant_id, permit_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, permit_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise HotWorkPermitStorageError(
                'Hot work permit registry storage unavailable') from None

    def create_permit(
            self, tenant_id, *, permit_label, site_label, work_type_label,
            status_label, valid_from, valid_to, warning_days=DEFAULT_WARNING_DAYS,
            actor=None, at=None, permit_id=None, **extra):
        """Create one caller-supplied synthetic own-tenant hot work permit."""
        if extra:
            raise HotWorkPermitValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        permit_display, permit_key = _clean_label(permit_label, 'permit_label')
        site_display, site_key = _clean_label(site_label, 'site_label')
        work_display, work_key = _clean_label(
            work_type_label, 'work_type_label')
        status_label = _clean_status_label(status_label)
        valid_from_iso = _clean_date(valid_from, 'valid_from')
        valid_to_iso = _clean_date(valid_to, 'valid_to')
        if valid_to_iso < valid_from_iso:
            raise HotWorkPermitValidationError(
                'valid_to must not be before valid_from')
        warning_days = _clean_warning_days(warning_days)
        actor = _clean_actor(actor)
        explicit_id = (
            None if permit_id is None else _clean_permit_id(permit_id))
        with self._lock:
            self._require_open()
            try:
                instant = self._resolve_instant(at)
                at_iso = _iso(instant)
                flags = _expiry_flags(valid_to_iso, warning_days, instant)
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    f'SELECT COUNT(*) FROM {HOT_WORK_PERMITS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) >= self.max_permits_per_tenant:
                    self._rollback_quietly()
                    raise HotWorkPermitLimitError(
                        'Hot work permit limit reached for this tenant')
                if explicit_id is not None:
                    existing = self._db.execute(
                        f'SELECT 1 FROM {HOT_WORK_PERMITS_TABLE}'
                        ' WHERE tenant_id=? AND permit_id=?',
                        (tenant_id, explicit_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        raise HotWorkPermitConflictError(
                            'Hot work permit already exists')
                    allocated_id = explicit_id
                else:
                    allocated_id = self._new_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {HOT_WORK_PERMITS_TABLE}('
                    'tenant_id, permit_id, permit_label, permit_key,'
                    ' site_label, site_key, work_type_label, work_type_key,'
                    ' status_label, valid_from, valid_to, warning_days,'
                    ' created_at, created_by)'
                    ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, allocated_id, permit_display, permit_key,
                     site_display, site_key, work_display, work_key,
                     status_label, valid_from_iso, valid_to_iso, warning_days,
                     at_iso, actor))
                created_detail = {
                    'permit_label': permit_display,
                    'site_label': site_display,
                    'work_type_label': work_display,
                    'status_label': status_label,
                    'valid_from': valid_from_iso,
                    'valid_to': valid_to_iso,
                    'warning_days': warning_days,
                    'expiry_state': flags['expiry_state'],
                    'days_until_expiry': flags['days_until_expiry'],
                    'expiry_flagged': flags['expiry_flagged'],
                }
                self._append_event_locked(
                    tenant_id, allocated_id, 'created', actor, at_iso,
                    created_detail)
                if flags['expiry_flagged']:
                    self._append_event_locked(
                        tenant_id, allocated_id, 'expiry_flagged', actor,
                        at_iso, {
                            'expiry_state': flags['expiry_state'],
                            'days_until_expiry': flags['days_until_expiry'],
                            'warning_days': warning_days,
                            'valid_to': valid_to_iso,
                            'status_label': status_label,
                        })
                row = self._fetch_locked(tenant_id, allocated_id)
                self._db.commit()
            except HotWorkPermitError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise HotWorkPermitStorageError(
                    'Hot work permit registry storage unavailable') from None
            if row is None:
                raise HotWorkPermitStorageError(
                    'Hot work permit registry storage unavailable')
            return self._public(row, instant)

    create_record = create_permit

    def get_permit(self, tenant_id, permit_id, *, at=None):
        """Return one own-tenant public permit or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        permit_id = _clean_permit_id(permit_id)
        instant = self._resolve_instant(at)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(tenant_id, permit_id)
            return None if row is None else self._public(row, instant)

    def _query_filters(
            self, tenant_id, *, status_label, site_label, work_type_label,
            permit_label, expiry_state):
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status_label is not None:
            clauses.append('status_label=?')
            params.append(status_label)
        if site_label is not None:
            _display, site_key = _clean_label(site_label, 'site_label')
            clauses.append('site_key=?')
            params.append(site_key)
        if work_type_label is not None:
            _display, work_key = _clean_label(
                work_type_label, 'work_type_label')
            clauses.append('work_type_key=?')
            params.append(work_key)
        if permit_label is not None:
            _display, permit_key = _clean_label(permit_label, 'permit_label')
            clauses.append('permit_key=?')
            params.append(permit_key)
        return clauses, params

    def _filtered_public(
            self, tenant_id, *, status_label=None, site_label=None,
            work_type_label=None, permit_label=None, expiry_state=None,
            at=None, order='valid'):
        tenant_id = _clean_tenant_id(tenant_id)
        if status_label is not None:
            status_label = _clean_status_label(status_label)
        if expiry_state is not None:
            expiry_state = _clean_expiry_state(expiry_state)
        instant = self._resolve_instant(at)
        clauses, params = self._query_filters(
            tenant_id, status_label=status_label, site_label=site_label,
            work_type_label=work_type_label, permit_label=permit_label,
            expiry_state=expiry_state)
        order_sql = (
            ' ORDER BY created_at ASC, permit_id ASC' if order == 'created'
            else ' ORDER BY valid_to ASC, permit_id ASC')
        query = (
            f'SELECT * FROM {HOT_WORK_PERMITS_TABLE} WHERE '
            + ' AND '.join(clauses) + order_sql)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise HotWorkPermitStorageError(
                    'Hot work permit registry storage unavailable') from None
            items = [self._public(row, instant) for row in rows]
        if expiry_state is not None:
            items = [item for item in items
                     if item['expiry_state'] == expiry_state]
        return items, instant

    def list_permits(
            self, tenant_id, *, status_label=None, site_label=None,
            work_type_label=None, permit_label=None, expiry_state=None,
            limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant permits deterministically with validated filters."""
        limit, offset = _clean_limit_offset(limit, offset)
        items, _instant = self._filtered_public(
            tenant_id, status_label=status_label, site_label=site_label,
            work_type_label=work_type_label, permit_label=permit_label,
            expiry_state=expiry_state, at=at)
        page = items[offset:offset + limit]
        return {'items': page, 'count': len(page)}

    def _flagged_query(self, tenant_id, expiry_state, *, include_closed,
                       limit, offset, at):
        tenant_id = _clean_tenant_id(tenant_id)
        if not isinstance(include_closed, bool):
            raise HotWorkPermitValidationError(
                'include_closed must be a boolean')
        limit, offset = _clean_limit_offset(limit, offset)
        items, instant = self._filtered_public(
            tenant_id, expiry_state=expiry_state, at=at)
        if not include_closed:
            items = [item for item in items
                     if item['status_label'] != 'closed']
        page = items[offset:offset + limit]
        return {'items': page, 'count': len(page)}, items, instant

    def expiring_soon(self, tenant_id, *, include_closed=False,
                      limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant hot work permits expiring within warning_days."""
        result, _all_items, _instant = self._flagged_query(
            tenant_id, 'expiring_soon', include_closed=include_closed,
            limit=limit, offset=offset, at=at)
        return result

    list_expiring = expiring_soon

    def expired_permits(self, tenant_id, *, include_closed=False,
                        limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant hot work permits past valid_to date."""
        result, _all_items, _instant = self._flagged_query(
            tenant_id, 'expired', include_closed=include_closed,
            limit=limit, offset=offset, at=at)
        return result

    list_expired = expired_permits

    def expiry_report(self, tenant_id, *, include_closed=False, at=None):
        """Return deterministic expiry counts + flagged items at one instant."""
        tenant_id = _clean_tenant_id(tenant_id)
        if not isinstance(include_closed, bool):
            raise HotWorkPermitValidationError(
                'include_closed must be a boolean')
        items, instant = self._filtered_public(
            tenant_id, expiry_state=None, at=at)
        considered = [
            item for item in items
            if include_closed or item['status_label'] != 'closed']
        flagged = [item for item in considered if item['expiry_flagged']]
        return {
            'tenant_id': tenant_id,
            'as_of_date': instant.date().isoformat(),
            'checked_at': _iso(instant),
            'include_closed': include_closed,
            'considered_count': len(considered),
            'normal_count': sum(
                1 for item in considered if item['expiry_state'] == 'normal'),
            'expiring_soon_count': sum(
                1 for item in considered
                if item['expiry_state'] == 'expiring_soon'),
            'expired_count': sum(
                1 for item in considered if item['expiry_state'] == 'expired'),
            'items': flagged,
            'count': len(flagged),
        }

    def rollup_permits(
            self, tenant_id, *, group_by='site', status_label=None,
            site_label=None, work_type_label=None, permit_label=None,
            expiry_state=None, at=None):
        """Deterministically aggregate own-tenant permits by site/type/status."""
        group_by = _clean_group_by(group_by)
        items, _instant = self._filtered_public(
            tenant_id, status_label=status_label, site_label=site_label,
            work_type_label=work_type_label, permit_label=permit_label,
            expiry_state=expiry_state, at=at, order='created')
        key_column = {
            'site': 'site_label', 'type': 'work_type_label',
            'status': 'status_label'}[group_by]
        groups = {}

        def _new_group(key, label):
            return {
                'group_key': key, 'label': label, 'permit_count': 0,
                'normal_count': 0, 'expiring_soon_count': 0,
                'expired_count': 0, 'requested_count': 0,
                'approved_count': 0, 'active_count': 0, 'closed_count': 0,
                'status_expired_count': 0,
            }

        totals = _new_group(None, None)
        for item in items:
            # Normalize grouping key consistently with filter keys.
            normalized_key = {
                'site': ' '.join(
                    unicodedata.normalize('NFKC', item['site_label']).split()
                ).casefold(),
                'type': ' '.join(
                    unicodedata.normalize(
                        'NFKC', item['work_type_label']).split()).casefold(),
                'status': item['status_label'],
            }[group_by]
            label = item[key_column]
            group = groups.get(normalized_key)
            if group is None:
                group = _new_group(normalized_key, label)
                groups[normalized_key] = group
            for target in (group, totals):
                target['permit_count'] += 1
                target[f"{item['expiry_state']}_count"] += 1
                status_key = (
                    'status_expired_count'
                    if item['status_label'] == 'expired'
                    else f"{item['status_label']}_count")
                target[status_key] += 1
        public_groups = []
        for key in sorted(groups):
            group = groups[key]
            public_groups.append({
                'group_key': group['group_key'],
                'label': group['label'],
                'permit_count': group['permit_count'],
                'normal_count': group['normal_count'],
                'expiring_soon_count': group['expiring_soon_count'],
                'expired_count': group['expired_count'],
                'requested_count': group['requested_count'],
                'approved_count': group['approved_count'],
                'active_count': group['active_count'],
                'closed_count': group['closed_count'],
                'status_expired_count': group['status_expired_count'],
            })
        return {
            'tenant_id': tenant_id,
            'group_by': group_by,
            'groups': public_groups,
            'group_count': len(public_groups),
            'total_permits': totals['permit_count'],
            'normal_count': totals['normal_count'],
            'expiring_soon_count': totals['expiring_soon_count'],
            'expired_count': totals['expired_count'],
            'requested_count': totals['requested_count'],
            'approved_count': totals['approved_count'],
            'active_count': totals['active_count'],
            'closed_count': totals['closed_count'],
            'status_expired_count': totals['status_expired_count'],
        }

    def site_rollup(self, tenant_id, *, status_label=None, site_label=None,
                    work_type_label=None, permit_label=None,
                    expiry_state=None, at=None):
        return self.rollup_permits(
            tenant_id, group_by='site', status_label=status_label,
            site_label=site_label, work_type_label=work_type_label,
            permit_label=permit_label, expiry_state=expiry_state, at=at)

    def type_rollup(self, tenant_id, *, status_label=None, site_label=None,
                    work_type_label=None, permit_label=None,
                    expiry_state=None, at=None):
        return self.rollup_permits(
            tenant_id, group_by='type', status_label=status_label,
            site_label=site_label, work_type_label=work_type_label,
            permit_label=permit_label, expiry_state=expiry_state, at=at)

    def status_rollup(self, tenant_id, *, status_label=None, site_label=None,
                      work_type_label=None, permit_label=None,
                      expiry_state=None, at=None):
        return self.rollup_permits(
            tenant_id, group_by='status', status_label=status_label,
            site_label=site_label, work_type_label=work_type_label,
            permit_label=permit_label, expiry_state=expiry_state, at=at)

    def list_history(self, tenant_id, permit_id=None, *, action=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only hot work permit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if permit_id is not None:
            clauses.append('permit_id=?')
            params.append(_clean_permit_id(permit_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {HOT_WORK_EVENTS_TABLE} WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise HotWorkPermitStorageError(
                    'Hot work permit registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_audit = list_history
    list_events = list_history
    permit_history = list_history


HotWorkPermitRegistry = PilotHotWorkPermitRegistry
PilotHotWorkPermitStore = PilotHotWorkPermitRegistry
HotWorkPermitStore = PilotHotWorkPermitRegistry

__all__ = [
    'HOT_WORK_PERMITS_TABLE',
    'HOT_WORK_EVENTS_TABLE',
    'PERMIT_ID_PREFIX',
    'PERMIT_ID_PATTERN',
    'PERMIT_STATUSES',
    'EXPIRY_STATES',
    'EVENT_ACTIONS',
    'GROUP_BYS',
    'DEFAULT_WARNING_DAYS',
    'MAX_WARNING_DAYS',
    'DEFAULT_MAX_PERMITS_PER_TENANT',
    'HARD_MAX_PERMITS_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_ACTOR_CHARS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'CALLER_SUPPLIED_NOTICE',
    'HotWorkPermitError',
    'HotWorkPermitValidationError',
    'HotWorkPermitSecretError',
    'HotWorkPermitPIIError',
    'HotWorkPermitNotFoundError',
    'HotWorkPermitConflictError',
    'HotWorkPermitLimitError',
    'HotWorkPermitStorageError',
    'PilotHotWorkPermitRegistry',
    'HotWorkPermitRegistry',
    'PilotHotWorkPermitStore',
    'HotWorkPermitStore',
]

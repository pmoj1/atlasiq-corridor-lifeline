"""Tenant-scoped pilot on-call rotation registry backend (A462, stdlib only).

Audit of existing code before adding this module (2026-12-22):
- ``pilot_shift_roster.py`` (A371) stores immutable per-driver shifts with
  site/role labels, absolute start/end instants, same-driver overlap rejection
  and hours totals; ``pilot_shift_handovers.py`` (A382) stores draft/submitted/
  acknowledged handovers; neither stores recurring on-call rotations, ordered
  member cycles, shift-length rotation schedules, who-is-on-call-at-instant
  calculation or override windows. No existing shift/roster capability is
  imported, duplicated or edited.
- ``pilot_escalation_policies.py`` (A381) stores ordered escalation role steps
  with delays; it is not an on-call rotation or override schedule and no paging
  or notification delivery exists. ``pilot_credential_rotation.py`` (A301)
  stores forced credential-rotation flags only; ``pilot_incident_downtime.py``
  (A376) stores incident/downtime labels; neither is a personnel rotation.
- ``pilot_shift_roster.py``/``pilot_shift_handovers.py``/``pilot_escalation_
  policies.py``/``pilot_invitations.py`` (A316) follow the existing private-
  SQLite 0600/0700 ``prepare_private_sqlite``, tenant-scoped composite primary
  keys, casefolded label keys, immutable/append-only SQLite triggers and fixed
  secret-free error patterns. A462 composes those patterns without editing any
  existing module, server, CLI, OpenAPI or frontend file. Repo-wide grep found
  no on-call rotation registry capability and the suggested paths
  ``corridor_lifeline/pilot_oncall_rotations.py`` +
  ``tests/test_pilot_oncall_rotations.py`` were free on origin.

What this module stores (labels only; synthetic/local use):
- Rotation definitions: caller-supplied bounded secret/PII-free rotation label,
  ordered caller-supplied member labels (labels only, never real people,
  emails, phone numbers, URLs, contact details or free text), positive integer
  shift length hours (1..720), and an explicit timezone-aware UTC rotation
  start instant. Rotation definitions are immutable and retained.
- Override windows: a caller-supplied member label (must match one configured
  rotation member by normalized key), explicit timezone-aware UTC starts_at /
  ends_at with half-open semantics ``[starts_at, ends_at)`` and ``ends_at >
  starts_at``; windows must start on/after the rotation start and must not
  overlap another override window for the same rotation. Overrides are
  immutable and retained.
- Audit events: append-only chronological events ``rotation_created`` and
  ``override_created`` with safe structural JSON detail only (rotation label,
  ordered member labels, shift length, rotation start or override label/window).
  No contact, paging, notification, dispatch, telemetry, pricing or customer
  columns exist.

No real people/contact handling, paging, SMS/email/notification sending,
network/provider call, deployment, secret, spending or external action occurs.
All values are caller-supplied synthetic labels/instants. Public records carry
``record_source='caller_supplied_synthetic'``, ``labels_only=True`` and false
``real_people``/``contact_details_used``/``paging_sent``/``notification_sent``/
``telemetry_connected`` flags plus ``external_calls=0``. **NOT YET READY FOR
PILOTS** retained.

Public contract:
- Constants: tables ``pilot_oncall_rotations``,
  ``pilot_oncall_rotation_members``, ``pilot_oncall_overrides``,
  ``pilot_oncall_rotation_events``; id prefixes/patterns ``rot_``/``ovr_``
  with 24 lowercase hex; ``EVENT_ACTIONS=('rotation_created',
  'override_created')``; bounds ``MAX_ROTATION_MEMBERS=100``,
  ``MIN_SHIFT_LENGTH_HOURS=1``, ``MAX_SHIFT_LENGTH_HOURS=720``,
  ``MAX_LABEL_CHARS=160``, list limit 1..500, offset 0..100000,
  ``RECORD_SOURCE``, ``REDACTED`` and ``LABEL_ONLY_NOTICE``.
- ``PilotOnCallRotationRegistry(path, *, now=None, id_generator=None)``
  (aliases ``OnCallRotationRegistry``, ``PilotOnCallRotationStore``,
  ``OnCallRotationStore``) opens private SQLite via ``prepare_private_sqlite``
  (0600 file / 0700 directory; ``:memory:`` supported; context manager;
  idempotent close; invalid/empty/symlink/directory paths fail safely with a
  fixed storage/validation error; closed stores refuse work). Future wiring
  should pass the existing private ``pilot.sqlite3`` path so existing
  backup/restore snapshots include these tables without adding a DB file.
  SQLite triggers reject UPDATE/DELETE on all four tables (records/events
  immutable/append-only retained; no delete API exists).
- ``create_rotation(tenant_id, *, rotation_label, member_labels,
  shift_length_hours, rotation_start, actor=None, at=None, rotation_id=None,
  **extra)`` validates clean trimmed UTF-8/control-free secret/PII-free labels
  (email/phone/URL/secret-like values rejected; spaces allowed in display;
  NFKC/whitespace/casefold keys), ordered non-empty unique member labels
  (1..100), strict integer shift length 1..720, finite aware UTC rotation_start
  (datetime/ISO-8601/epoch normalized UTC microseconds), bounded actor (default
  ``system``; sensitive/PII-like actor stored ``[REDACTED]``), explicit/injected
  aware UTC moment ``at`` and optional explicit ``rot_`` id or deterministic
  ``id_generator(prefix)`` allocation with 8 collision retries. Extra fields are
  rejected fixed ``Unsupported fields are not accepted``. Explicit duplicate
  rotation id in the same tenant raises
  ``OnCallRotationConflictError('On-call rotation already exists')`` with no
  mutation; same ids/labels may exist independently across tenants. Atomically
  inserts rotation + ordered member rows + one ``rotation_created`` event and
  returns the public rotation record with keys ``rotation_id``, ``tenant_id``,
  ``rotation_label``, ``member_labels`` (ordered list), ``member_count``,
  ``shift_length_hours``, ``rotation_start``, ``created_at``, ``created_by``
  plus honesty flags.
- ``get_rotation(tenant_id, rotation_id)`` returns own-tenant public rotation
  or ``None`` for foreign/missing ids. ``list_rotations(tenant_id, *,
  rotation_label=None, limit=200, offset=0)`` returns own-tenant rotations
  ordered ``created_at DESC, rotation_id ASC`` with optional normalized label
  filter and ``{'items', 'count'}`` pagination.
- ``create_override(tenant_id, rotation_id, *, member_label, starts_at,
  ends_at, actor=None, at=None, override_id=None, **extra)`` validates own
  tenant rotation (foreign/missing raises generic
  ``OnCallRotationNotFoundError('On-call rotation not found')`` with no
  mutation), clean member label matching a configured rotation member by
  casefold key (canonical stored member label used), aware UTC ``starts_at`` /
  ``ends_at`` with ``ends_at > starts_at`` and ``starts_at >= rotation_start``,
  actor/moment/id rules and fixed extra rejection. Same-rotation overlap with
  any existing override window (half-open ``[start, end)``; touching endpoints
  allowed) raises ``OnCallOverrideOverlapError('Override window overlaps an
  existing override for this rotation')`` with no mutation/event. Explicit
  duplicate override id in same tenant raises
  ``OnCallRotationConflictError('On-call override already exists')``; generated
  id collision retries (8). Atomically inserts override + one ``override_created``
  event and returns public override keys ``override_id``, ``tenant_id``,
  ``rotation_id``, ``member_label``, ``starts_at``, ``ends_at``, ``created_at``,
  ``created_by`` plus honesty flags.
- ``get_override(tenant_id, override_id)`` returns own-tenant public override
  or ``None`` (foreign/missing). ``list_overrides(tenant_id, *,
  rotation_id=None, limit=200, offset=0)`` returns own-tenant overrides ordered
  ``starts_at ASC, override_id ASC`` with validated filters/pagination.
- ``who_is_on_call(tenant_id, rotation_id, *, at=None)`` (alias
  ``who_is_on_call_at``) is deterministic for one explicit aware UTC instant
  ``at`` or the injected clock when omitted. Missing/foreign rotation returns
  ``None``. Before ``rotation_start`` it returns ``status='not_started'`` with
  all member/shift/override fields ``None``. At/after start, scheduled shift
  index is exact floor elapsed-microseconds // (shift_length_hours * 3600 *
  1_000_000), member index is ``shift_index % member_count`` and scheduled
  ``[shift_start, shift_end)`` boundaries follow the rotation start; an active
  override with ``starts_at <= evaluated_at < ends_at`` replaces the effective
  member (``source='override'``, ``override_id``/``override_start``/
  ``override_end`` set, scheduled member/shift fields retained for context).
  Result keys are ``rotation_id``, ``tenant_id``, ``rotation_label``,
  ``rotation_start``, ``evaluated_at``, ``status``, ``member_label``,
  ``member_index``, ``scheduled_member_label``, ``scheduled_member_index``,
  ``source``, ``override_id``, ``override_start``, ``override_end``,
  ``shift_index``, ``shift_start``, ``shift_end``, ``shift_length_hours``,
  ``member_count``, ``record_source``, ``labels_only=True``, ``real_people``,
  ``contact_details_used``, ``paging_sent``, ``notification_sent``,
  ``telemetry_connected`` and ``external_calls=0``. No paging/notification is
  sent or queued by this calculation.
- ``list_events(tenant_id, *, rotation_id=None, override_id=None, action=None,
  limit=200, offset=0)`` (aliases ``list_history``/``list_audit``) returns
  own-tenant chronological append-only audit events with fixed keys
  ``event_id``, ``tenant_id``, ``rotation_id``, ``override_id``, ``action``,
  ``actor``, ``at``, ``detail``, validated filters and pagination.
- Strict tenant isolation: every read/write/list/query filters by ``tenant_id``;
  same ids/labels/windows may exist independently across tenants; foreign ids
  never leak. All validation/secret/PII/conflict/overlap/not-found/storage/
  clock/id-generator errors have fixed bounded secret-free messages never
  echoing raw inputs, ids, labels, times, secrets or paths. Imports only stdlib
  plus ``prepare_private_sqlite``; no network/paging/email/notification,
  deployment or external call occurs. Deterministic synthetic tests only.
  **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
import unicodedata

from .tenant_auth import prepare_private_sqlite

ROTATION_TABLE = 'pilot_oncall_rotations'
MEMBERS_TABLE = 'pilot_oncall_rotation_members'
OVERRIDES_TABLE = 'pilot_oncall_overrides'
EVENTS_TABLE = 'pilot_oncall_rotation_events'
ROTATION_ID_PREFIX = 'rot_'
OVERRIDE_ID_PREFIX = 'ovr_'
ROTATION_ID_PATTERN = r'^rot_[0-9a-f]{24}$'
OVERRIDE_ID_PATTERN = r'^ovr_[0-9a-f]{24}$'
ROTATION_FORMAT = 'atlasiq-pilot-oncall-rotation'
ROTATION_VERSION = 1
EVENT_ACTIONS = ('rotation_created', 'override_created')
RECORD_SOURCE = 'caller_supplied_synthetic'
MIN_SHIFT_LENGTH_HOURS = 1
MAX_SHIFT_LENGTH_HOURS = 720
MAX_ROTATION_MEMBERS = 100
MAX_LABEL_CHARS = 160
MAX_TENANT_ID_LENGTH = 200
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
MICROSECONDS_PER_HOUR = 3600 * 1_000_000
REDACTED = '[REDACTED]'
LABEL_ONLY_NOTICE = (
    'Synthetic caller-supplied on-call rotation labels and times only; no real '
    'people, contact details, paging, notification sending, telemetry, '
    'dispatch or compliance claim.'
)

_ROTATION_ID_RE = re.compile(ROTATION_ID_PATTERN)
_OVERRIDE_ID_RE = re.compile(OVERRIDE_ID_PATTERN)
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key|'
    r'session|otp|bearer|signature)\s*[:=])|^\s*bearer\s+\S+|'
    r'(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|'
    r'pbkdf2_sha256\$[0-9]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----|'
    r'\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}|'
    r'eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
)
_PII_TEXT = re.compile(
    r'(?:[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'
    r'|\+?\d[\d\s().-]{7,}\d'
    r'|\b\d{9,}\b)')
_URL_RE = re.compile(r'(?i)\b(?:https?|ftp)://\S+')

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {ROTATION_TABLE} (
    tenant_id TEXT NOT NULL,
    rotation_id TEXT NOT NULL,
    rotation_label TEXT NOT NULL,
    rotation_label_key TEXT NOT NULL,
    shift_length_hours INTEGER NOT NULL CHECK(
        shift_length_hours >= 1 AND shift_length_hours <= 720),
    rotation_start TEXT NOT NULL,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, rotation_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_oncall_rotations_created
    ON {ROTATION_TABLE}(tenant_id, created_at DESC, rotation_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_oncall_rotations_label
    ON {ROTATION_TABLE}(tenant_id, rotation_label_key, rotation_id);
CREATE TABLE IF NOT EXISTS {MEMBERS_TABLE} (
    tenant_id TEXT NOT NULL,
    rotation_id TEXT NOT NULL,
    member_index INTEGER NOT NULL CHECK(member_index >= 0),
    member_label TEXT NOT NULL,
    member_key TEXT NOT NULL,
    PRIMARY KEY(tenant_id, rotation_id, member_index),
    UNIQUE(tenant_id, rotation_id, member_key)
);
CREATE TABLE IF NOT EXISTS {OVERRIDES_TABLE} (
    tenant_id TEXT NOT NULL,
    override_id TEXT NOT NULL,
    rotation_id TEXT NOT NULL,
    member_label TEXT NOT NULL,
    member_key TEXT NOT NULL,
    starts_at TEXT NOT NULL,
    ends_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    PRIMARY KEY(tenant_id, override_id),
    CHECK(ends_at > starts_at)
);
CREATE INDEX IF NOT EXISTS idx_pilot_oncall_overrides_window
    ON {OVERRIDES_TABLE}(tenant_id, rotation_id, starts_at, ends_at, override_id);
CREATE INDEX IF NOT EXISTS idx_pilot_oncall_overrides_order
    ON {OVERRIDES_TABLE}(tenant_id, starts_at ASC, override_id ASC);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    rotation_id TEXT NOT NULL,
    override_id TEXT,
    action TEXT NOT NULL CHECK(
        action IN ('rotation_created', 'override_created')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_oncall_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE INDEX IF NOT EXISTS idx_pilot_oncall_events_rotation
    ON {EVENTS_TABLE}(tenant_id, rotation_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_oncall_rotations_no_update
    BEFORE UPDATE ON {ROTATION_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot on-call rotations are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_oncall_rotations_no_delete
    BEFORE DELETE ON {ROTATION_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot on-call rotations are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_oncall_members_no_update
    BEFORE UPDATE ON {MEMBERS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot on-call members are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_oncall_members_no_delete
    BEFORE DELETE ON {MEMBERS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot on-call members are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_oncall_overrides_no_update
    BEFORE UPDATE ON {OVERRIDES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot on-call overrides are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_oncall_overrides_no_delete
    BEFORE DELETE ON {OVERRIDES_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot on-call overrides are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_oncall_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot on-call events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_oncall_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot on-call events are append-only'); END;
"""


class OnCallRotationError(ValueError):
    """Fixed, secret-free on-call rotation registry error base."""

    status = 400
    code = 'oncall_rotation_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class OnCallRotationValidationError(OnCallRotationError):
    status = 422
    code = 'oncall_validation_error'


class OnCallRotationSecretError(OnCallRotationValidationError):
    code = 'oncall_secret_error'


class OnCallRotationPIIError(OnCallRotationValidationError):
    code = 'oncall_pii_error'


class OnCallRotationConflictError(OnCallRotationError):
    status = 409
    code = 'oncall_conflict'


class OnCallOverrideOverlapError(OnCallRotationConflictError):
    code = 'oncall_override_overlap'


class OnCallRotationNotFoundError(OnCallRotationError):
    status = 404
    code = 'oncall_not_found'


class OnCallRotationStorageError(OnCallRotationError):
    status = 503
    code = 'oncall_storage_unavailable'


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
        or _PII_TEXT.search(value)
        or _URL_RE.search(value))


def _clean_tenant_id(tenant_id):
    if (not isinstance(tenant_id, str) or not tenant_id
            or len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise OnCallRotationValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise OnCallRotationSecretError(
            'tenant_id must not contain secret-like values')
    if _PII_TEXT.search(tenant_id) or _URL_RE.search(tenant_id):
        raise OnCallRotationPIIError(
            'tenant_id must not contain personal or contact-like values')
    return tenant_id


def _clean_label(value, label):
    if not isinstance(value, str):
        raise OnCallRotationValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise OnCallRotationValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise OnCallRotationValidationError(label + ' is required')
    if len(cleaned) > MAX_LABEL_CHARS:
        raise OnCallRotationValidationError(
            label + ' must be at most %d characters' % MAX_LABEL_CHARS)
    if _SECRET_TEXT.search(cleaned):
        raise OnCallRotationSecretError(
            label + ' must not contain secret-like values')
    if _PII_TEXT.search(cleaned) or _URL_RE.search(cleaned):
        raise OnCallRotationPIIError(
            label + ' must not contain personal or contact-like values')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key:
        raise OnCallRotationValidationError(label + ' is invalid')
    return cleaned, key


def _clean_member_labels(value):
    if (isinstance(value, (str, bytes))
            or not isinstance(value, (list, tuple))):
        raise OnCallRotationValidationError(
            'member_labels must be a non-empty list or tuple')
    if not value:
        raise OnCallRotationValidationError(
            'member_labels must be a non-empty list or tuple')
    if len(value) > MAX_ROTATION_MEMBERS:
        raise OnCallRotationValidationError(
            'member_labels must contain at most %d labels'
            % MAX_ROTATION_MEMBERS)
    labels = []
    keys = []
    seen = set()
    for item in value:
        label, key = _clean_label(item, 'member_label')
        if key in seen:
            raise OnCallRotationValidationError(
                'member_labels must not contain duplicate labels')
        seen.add(key)
        labels.append(label)
        keys.append(key)
    return tuple(labels), tuple(keys)


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise OnCallRotationValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise OnCallRotationValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise OnCallRotationValidationError('actor is invalid')
    if _contains_sensitive(cleaned):
        return REDACTED
    return cleaned


def _clean_rotation_id(rotation_id):
    if (not isinstance(rotation_id, str)
            or _ROTATION_ID_RE.fullmatch(rotation_id) is None):
        raise OnCallRotationValidationError('rotation_id is invalid')
    return rotation_id


def _clean_override_id(override_id):
    if (not isinstance(override_id, str)
            or _OVERRIDE_ID_RE.fullmatch(override_id) is None):
        raise OnCallRotationValidationError('override_id is invalid')
    return override_id


def _clean_shift_length_hours(value):
    if (type(value) is not int
            or not MIN_SHIFT_LENGTH_HOURS <= value <= MAX_SHIFT_LENGTH_HOURS):
        raise OnCallRotationValidationError(
            'shift_length_hours must be an integer from %d to %d'
            % (MIN_SHIFT_LENGTH_HOURS, MAX_SHIFT_LENGTH_HOURS))
    return value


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


def _clean_instant(value, label):
    try:
        return _parse_instant(value)
    except ValueError:
        raise OnCallRotationValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise OnCallRotationValidationError(
            'limit must be an integer from 1 to %d' % MAX_LIST_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise OnCallRotationValidationError(
            'offset must be an integer from 0 to %d' % MAX_LIST_OFFSET)
    return limit, offset


def _clean_action(action):
    if not isinstance(action, str) or action not in EVENT_ACTIONS:
        raise OnCallRotationValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return action


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


class PilotOnCallRotationRegistry:
    """Private SQLite-backed tenant-scoped on-call rotation registry."""

    def __init__(self, path, *, now=None, id_generator=None):
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise OnCallRotationValidationError('path is invalid') from None
        if now is not None and not callable(now):
            raise OnCallRotationValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise OnCallRotationValidationError(
                'id_generator must be callable')
        self._now = time.time if now is None else now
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
            raise OnCallRotationStorageError(
                'On-call rotation storage unavailable') from None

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
            raise OnCallRotationStorageError(
                'On-call rotation storage unavailable')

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
                raise OnCallRotationError(
                    'On-call rotation clock is invalid') from None
            try:
                return _parse_instant(value)
            except ValueError:
                raise OnCallRotationError(
                    'On-call rotation clock is invalid') from None
        return _clean_instant(at, 'at')

    def _new_id(self, prefix, pattern):
        if self._id_generator is None:
            return prefix + secrets.token_hex(12)
        try:
            value = self._id_generator(prefix)
        except Exception:
            raise OnCallRotationError(
                'On-call id generator is invalid') from None
        if not isinstance(value, str) or pattern.fullmatch(value) is None:
            raise OnCallRotationError(
                'On-call id generator is invalid')
        return value

    def _new_rotation_id(self):
        return self._new_id(ROTATION_ID_PREFIX, _ROTATION_ID_RE)

    def _new_override_id(self):
        return self._new_id(OVERRIDE_ID_PREFIX, _OVERRIDE_ID_RE)

    @staticmethod
    def _fetch_rotation_locked(db, tenant_id, rotation_id):
        try:
            return db.execute(
                'SELECT * FROM ' + ROTATION_TABLE +
                ' WHERE tenant_id=? AND rotation_id=?',
                (tenant_id, rotation_id)).fetchone()
        except sqlite3.Error:
            raise OnCallRotationStorageError(
                'On-call rotation storage unavailable') from None

    @staticmethod
    def _member_rows_locked(db, tenant_id, rotation_id):
        try:
            return db.execute(
                'SELECT * FROM ' + MEMBERS_TABLE +
                ' WHERE tenant_id=? AND rotation_id=?'
                ' ORDER BY member_index ASC',
                (tenant_id, rotation_id)).fetchall()
        except sqlite3.Error:
            raise OnCallRotationStorageError(
                'On-call rotation storage unavailable') from None

    @staticmethod
    def _fetch_override_locked(db, tenant_id, override_id):
        try:
            return db.execute(
                'SELECT * FROM ' + OVERRIDES_TABLE +
                ' WHERE tenant_id=? AND override_id=?',
                (tenant_id, override_id)).fetchone()
        except sqlite3.Error:
            raise OnCallRotationStorageError(
                'On-call rotation storage unavailable') from None

    @staticmethod
    def _append_event_locked(db, tenant_id, rotation_id, override_id,
                             action, actor, at, detail):
        try:
            db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,rotation_id,override_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?,?)',
                (tenant_id, rotation_id, override_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise OnCallRotationStorageError(
                'On-call rotation storage unavailable') from None

    @staticmethod
    def _public_rotation(row, member_rows):
        if not member_rows:
            raise OnCallRotationStorageError(
                'On-call rotation storage unavailable')
        try:
            member_labels = [member['member_label'] for member in member_rows]
            shift_length_hours = int(row['shift_length_hours'])
            if not (MIN_SHIFT_LENGTH_HOURS <= shift_length_hours
                    <= MAX_SHIFT_LENGTH_HOURS):
                raise ValueError
            _parse_instant(row['rotation_start'])
        except (TypeError, ValueError, KeyError):
            raise OnCallRotationStorageError(
                'On-call rotation storage unavailable') from None
        return {
            'rotation_id': row['rotation_id'],
            'tenant_id': row['tenant_id'],
            'rotation_label': row['rotation_label'],
            'member_labels': member_labels,
            'member_count': len(member_labels),
            'shift_length_hours': shift_length_hours,
            'rotation_start': row['rotation_start'],
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'record_source': RECORD_SOURCE,
            'labels_only': True,
            'real_people': False,
            'contact_details_used': False,
            'paging_sent': False,
            'notification_sent': False,
            'telemetry_connected': False,
            'external_calls': 0,
        }

    @staticmethod
    def _public_override(row):
        return {
            'override_id': row['override_id'],
            'tenant_id': row['tenant_id'],
            'rotation_id': row['rotation_id'],
            'member_label': row['member_label'],
            'starts_at': row['starts_at'],
            'ends_at': row['ends_at'],
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'record_source': RECORD_SOURCE,
            'labels_only': True,
            'real_people': False,
            'contact_details_used': False,
            'paging_sent': False,
            'notification_sent': False,
            'telemetry_connected': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise OnCallRotationStorageError(
                'On-call rotation storage unavailable') from None
        if not isinstance(detail, dict):
            raise OnCallRotationStorageError(
                'On-call rotation storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'rotation_id': row['rotation_id'],
            'override_id': row['override_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def create_rotation(self, tenant_id, *, rotation_label, member_labels,
                        shift_length_hours, rotation_start, actor=None,
                        at=None, rotation_id=None, **extra):
        """Create one immutable own-tenant rotation definition + audit event."""
        if extra:
            raise OnCallRotationValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        rotation_label, rotation_label_key = _clean_label(
            rotation_label, 'rotation_label')
        labels, keys = _clean_member_labels(member_labels)
        shift_length_hours = _clean_shift_length_hours(shift_length_hours)
        rotation_start_dt = _clean_instant(rotation_start, 'rotation_start')
        rotation_start_iso = _iso(rotation_start_dt)
        actor = _clean_actor(actor)
        explicit_id = rotation_id is not None
        if explicit_id:
            rotation_id = _clean_rotation_id(rotation_id)
        detail = {
            'rotation_label': rotation_label,
            'member_labels': list(labels),
            'shift_length_hours': shift_length_hours,
            'rotation_start': rotation_start_iso,
        }
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                candidate = (rotation_id if explicit_id
                             else self._new_rotation_id())
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    existing = self._fetch_rotation_locked(
                        self._db, tenant_id, candidate)
                    if existing is not None:
                        self._rollback_quietly()
                        if explicit_id:
                            raise OnCallRotationConflictError(
                                'On-call rotation already exists')
                        continue
                    self._db.execute(
                        'INSERT INTO ' + ROTATION_TABLE +
                        '(tenant_id,rotation_id,rotation_label,'
                        'rotation_label_key,shift_length_hours,rotation_start,'
                        'created_at,created_by) VALUES(?,?,?,?,?,?,?,?)',
                        (tenant_id, candidate, rotation_label,
                         rotation_label_key, shift_length_hours,
                         rotation_start_iso, stamp, actor))
                    for index, (label, key) in enumerate(zip(labels, keys)):
                        self._db.execute(
                            'INSERT INTO ' + MEMBERS_TABLE +
                            '(tenant_id,rotation_id,member_index,member_label,'
                            'member_key) VALUES(?,?,?,?,?)',
                            (tenant_id, candidate, index, label, key))
                    self._append_event_locked(
                        self._db, tenant_id, candidate, None,
                        'rotation_created', actor, stamp, detail)
                    row = self._fetch_rotation_locked(
                        self._db, tenant_id, candidate)
                    member_rows = self._member_rows_locked(
                        self._db, tenant_id, candidate)
                    self._db.commit()
                    if row is None:
                        raise OnCallRotationStorageError(
                            'On-call rotation storage unavailable')
                    return self._public_rotation(row, member_rows)
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    if explicit_id:
                        raise OnCallRotationConflictError(
                            'On-call rotation already exists') from None
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise OnCallRotationStorageError(
                        'On-call rotation storage unavailable') from None
                except OnCallRotationError:
                    self._rollback_quietly()
                    raise
            raise OnCallRotationStorageError(
                'Could not allocate on-call rotation id')

    def get_rotation(self, tenant_id, rotation_id):
        """Return own-tenant public rotation or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        rotation_id = _clean_rotation_id(rotation_id)
        with self._lock:
            self._require_open()
            row = self._fetch_rotation_locked(
                self._db, tenant_id, rotation_id)
            if row is None:
                return None
            members = self._member_rows_locked(
                self._db, tenant_id, rotation_id)
            return self._public_rotation(row, members)

    def list_rotations(self, tenant_id, *, rotation_label=None,
                       limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant rotations ordered created_at DESC, rotation_id ASC."""
        tenant_id = _clean_tenant_id(tenant_id)
        label_key = None
        if rotation_label is not None:
            label_key = _clean_label(rotation_label, 'rotation_label')[1]
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if label_key is not None:
            clauses.append('rotation_label_key=?')
            params.append(label_key)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + ROTATION_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY created_at DESC, rotation_id ASC'
                    ' LIMIT ? OFFSET ?', tuple(params)).fetchall()
            except sqlite3.Error:
                raise OnCallRotationStorageError(
                    'On-call rotation storage unavailable') from None
            items = []
            for row in rows:
                members = self._member_rows_locked(
                    self._db, tenant_id, row['rotation_id'])
                items.append(self._public_rotation(row, members))
            return {'items': items, 'count': len(items)}

    def create_override(self, tenant_id, rotation_id, *, member_label,
                        starts_at, ends_at, actor=None, at=None,
                        override_id=None, **extra):
        """Create one immutable own-tenant override window + audit event."""
        if extra:
            raise OnCallRotationValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        rotation_id = _clean_rotation_id(rotation_id)
        member_label, member_key = _clean_label(member_label, 'member_label')
        starts_dt = _clean_instant(starts_at, 'starts_at')
        ends_dt = _clean_instant(ends_at, 'ends_at')
        if ends_dt <= starts_dt:
            raise OnCallRotationValidationError(
                'ends_at must be after starts_at')
        starts_iso = _iso(starts_dt)
        ends_iso = _iso(ends_dt)
        actor = _clean_actor(actor)
        explicit_id = override_id is not None
        if explicit_id:
            override_id = _clean_override_id(override_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            rotation = self._fetch_rotation_locked(
                self._db, tenant_id, rotation_id)
            if rotation is None:
                raise OnCallRotationNotFoundError(
                    'On-call rotation not found')
            try:
                rotation_start_dt = _parse_instant(rotation['rotation_start'])
            except ValueError:
                raise OnCallRotationStorageError(
                    'On-call rotation storage unavailable') from None
            if starts_dt < rotation_start_dt:
                raise OnCallRotationValidationError(
                    'starts_at must be on or after rotation_start')
            member_rows = self._member_rows_locked(
                self._db, tenant_id, rotation_id)
            canonical_label = None
            canonical_key = None
            for member in member_rows:
                if member['member_key'] == member_key:
                    canonical_label = member['member_label']
                    canonical_key = member['member_key']
                    break
            if canonical_label is None:
                raise OnCallRotationValidationError(
                    'member_label must be one of the rotation members')
            detail = {
                'member_label': canonical_label,
                'starts_at': starts_iso,
                'ends_at': ends_iso,
            }
            for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                candidate = (override_id if explicit_id
                             else self._new_override_id())
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    existing = self._fetch_override_locked(
                        self._db, tenant_id, candidate)
                    if existing is not None:
                        self._rollback_quietly()
                        if explicit_id:
                            raise OnCallRotationConflictError(
                                'On-call override already exists')
                        continue
                    overlap = self._db.execute(
                        'SELECT 1 FROM ' + OVERRIDES_TABLE +
                        ' WHERE tenant_id=? AND rotation_id=?'
                        ' AND starts_at < ? AND ends_at > ? LIMIT 1',
                        (tenant_id, rotation_id, ends_iso, starts_iso)
                    ).fetchone()
                    if overlap is not None:
                        self._rollback_quietly()
                        raise OnCallOverrideOverlapError(
                            'Override window overlaps an existing override '
                            'for this rotation')
                    self._db.execute(
                        'INSERT INTO ' + OVERRIDES_TABLE +
                        '(tenant_id,override_id,rotation_id,member_label,'
                        'member_key,starts_at,ends_at,created_at,created_by)'
                        ' VALUES(?,?,?,?,?,?,?,?,?)',
                        (tenant_id, candidate, rotation_id,
                         canonical_label, canonical_key, starts_iso,
                         ends_iso, stamp, actor))
                    self._append_event_locked(
                        self._db, tenant_id, rotation_id, candidate,
                        'override_created', actor, stamp, detail)
                    row = self._fetch_override_locked(
                        self._db, tenant_id, candidate)
                    self._db.commit()
                    if row is None:
                        raise OnCallRotationStorageError(
                            'On-call rotation storage unavailable')
                    return self._public_override(row)
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    if explicit_id:
                        raise OnCallRotationConflictError(
                            'On-call override already exists') from None
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise OnCallRotationStorageError(
                        'On-call rotation storage unavailable') from None
                except OnCallRotationError:
                    self._rollback_quietly()
                    raise
            raise OnCallRotationStorageError(
                'Could not allocate on-call override id')

    def get_override(self, tenant_id, override_id):
        """Return own-tenant public override or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        override_id = _clean_override_id(override_id)
        with self._lock:
            self._require_open()
            row = self._fetch_override_locked(
                self._db, tenant_id, override_id)
            return None if row is None else self._public_override(row)

    def list_overrides(self, tenant_id, *, rotation_id=None,
                       limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant overrides ordered starts_at ASC, override_id ASC."""
        tenant_id = _clean_tenant_id(tenant_id)
        if rotation_id is not None:
            rotation_id = _clean_rotation_id(rotation_id)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if rotation_id is not None:
            clauses.append('rotation_id=?')
            params.append(rotation_id)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + OVERRIDES_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY starts_at ASC, override_id ASC'
                    ' LIMIT ? OFFSET ?', tuple(params)).fetchall()
            except sqlite3.Error:
                raise OnCallRotationStorageError(
                    'On-call rotation storage unavailable') from None
            items = [self._public_override(row) for row in rows]
            return {'items': items, 'count': len(items)}

    def who_is_on_call(self, tenant_id, rotation_id, *, at=None):
        """Return deterministic own-tenant on-call result at one UTC instant."""
        tenant_id = _clean_tenant_id(tenant_id)
        rotation_id = _clean_rotation_id(rotation_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            evaluated_iso = _iso(moment)
            row = self._fetch_rotation_locked(
                self._db, tenant_id, rotation_id)
            if row is None:
                return None
            member_rows = self._member_rows_locked(
                self._db, tenant_id, rotation_id)
            if not member_rows:
                raise OnCallRotationStorageError(
                    'On-call rotation storage unavailable')
            try:
                rotation_start_dt = _parse_instant(row['rotation_start'])
                shift_length_hours = int(row['shift_length_hours'])
                if not (MIN_SHIFT_LENGTH_HOURS <= shift_length_hours
                        <= MAX_SHIFT_LENGTH_HOURS):
                    raise ValueError
            except (TypeError, ValueError):
                raise OnCallRotationStorageError(
                    'On-call rotation storage unavailable') from None
            base = {
                'rotation_id': rotation_id,
                'tenant_id': tenant_id,
                'rotation_label': row['rotation_label'],
                'rotation_start': row['rotation_start'],
                'evaluated_at': evaluated_iso,
                'shift_length_hours': shift_length_hours,
                'member_count': len(member_rows),
                'record_source': RECORD_SOURCE,
                'labels_only': True,
                'real_people': False,
                'contact_details_used': False,
                'paging_sent': False,
                'notification_sent': False,
                'telemetry_connected': False,
                'external_calls': 0,
            }
            if moment < rotation_start_dt:
                base.update({
                    'status': 'not_started',
                    'member_label': None,
                    'member_index': None,
                    'scheduled_member_label': None,
                    'scheduled_member_index': None,
                    'source': 'none',
                    'override_id': None,
                    'override_start': None,
                    'override_end': None,
                    'shift_index': None,
                    'shift_start': None,
                    'shift_end': None,
                })
                return base
            elapsed_us = (moment - rotation_start_dt) // timedelta(
                microseconds=1)
            shift_us = shift_length_hours * MICROSECONDS_PER_HOUR
            shift_index = elapsed_us // shift_us
            try:
                shift_start = rotation_start_dt + timedelta(
                    microseconds=shift_index * shift_us)
                shift_end = shift_start + timedelta(microseconds=shift_us)
            except OverflowError:
                raise OnCallRotationError(
                    'On-call rotation instant is out of range') from None
            scheduled_index = shift_index % len(member_rows)
            scheduled_row = member_rows[scheduled_index]
            scheduled_label = scheduled_row['member_label']
            try:
                active = self._db.execute(
                    'SELECT * FROM ' + OVERRIDES_TABLE +
                    ' WHERE tenant_id=? AND rotation_id=?'
                    ' AND starts_at <= ? AND ends_at > ?'
                    ' ORDER BY starts_at ASC, override_id ASC LIMIT 1',
                    (tenant_id, rotation_id, evaluated_iso,
                     evaluated_iso)).fetchone()
            except sqlite3.Error:
                raise OnCallRotationStorageError(
                    'On-call rotation storage unavailable') from None
            if active is None:
                source = 'rotation'
                override_id = None
                override_start = None
                override_end = None
                member_label = scheduled_label
                member_index = scheduled_index
            else:
                source = 'override'
                override_id = active['override_id']
                override_start = active['starts_at']
                override_end = active['ends_at']
                member_label = active['member_label']
                member_index = None
                for index, member in enumerate(member_rows):
                    if member['member_key'] == active['member_key']:
                        member_index = index
                        break
                if member_index is None:
                    raise OnCallRotationStorageError(
                        'On-call rotation storage unavailable')
            base.update({
                'status': 'on_call',
                'member_label': member_label,
                'member_index': member_index,
                'scheduled_member_label': scheduled_label,
                'scheduled_member_index': scheduled_index,
                'source': source,
                'override_id': override_id,
                'override_start': override_start,
                'override_end': override_end,
                'shift_index': shift_index,
                'shift_start': _iso(shift_start),
                'shift_end': _iso(shift_end),
            })
            return base

    who_is_on_call_at = who_is_on_call

    def list_events(self, tenant_id, *, rotation_id=None, override_id=None,
                    action=None, limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant chronological append-only rotation audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if rotation_id is not None:
            rotation_id = _clean_rotation_id(rotation_id)
        if override_id is not None:
            override_id = _clean_override_id(override_id)
        if action is not None:
            action = _clean_action(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if rotation_id is not None:
            clauses.append('rotation_id=?')
            params.append(rotation_id)
        if override_id is not None:
            clauses.append('override_id=?')
            params.append(override_id)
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
                    tuple(params)).fetchall()
            except sqlite3.Error:
                raise OnCallRotationStorageError(
                    'On-call rotation storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events
    list_audit = list_events


OnCallRotationRegistry = PilotOnCallRotationRegistry
PilotOnCallRotationStore = PilotOnCallRotationRegistry
OnCallRotationStore = PilotOnCallRotationRegistry

__all__ = [
    'DEFAULT_LIST_LIMIT',
    'EVENTS_TABLE',
    'EVENT_ACTIONS',
    'ID_ALLOCATION_ATTEMPTS',
    'LABEL_ONLY_NOTICE',
    'MAX_ACTOR_CHARS',
    'MAX_LABEL_CHARS',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'MAX_ROTATION_MEMBERS',
    'MAX_SHIFT_LENGTH_HOURS',
    'MAX_TENANT_ID_LENGTH',
    'MEMBERS_TABLE',
    'MICROSECONDS_PER_HOUR',
    'MIN_SHIFT_LENGTH_HOURS',
    'OVERRIDES_TABLE',
    'OVERRIDE_ID_PATTERN',
    'OVERRIDE_ID_PREFIX',
    'OnCallOverrideOverlapError',
    'OnCallRotationConflictError',
    'OnCallRotationError',
    'OnCallRotationNotFoundError',
    'OnCallRotationPIIError',
    'OnCallRotationRegistry',
    'OnCallRotationSecretError',
    'OnCallRotationStorageError',
    'OnCallRotationStore',
    'OnCallRotationValidationError',
    'PilotOnCallRotationRegistry',
    'PilotOnCallRotationStore',
    'RECORD_SOURCE',
    'REDACTED',
    'ROTATION_FORMAT',
    'ROTATION_ID_PATTERN',
    'ROTATION_ID_PREFIX',
    'ROTATION_TABLE',
    'ROTATION_VERSION',
]

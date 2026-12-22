"""Tenant-scoped pilot confined space registry backend (A408, stdlib only).

Audit of related existing pilot modules before adding this module (2026-12-22):
- ``pilot_fire_equipment.py`` (A399) stores fire-equipment asset/type/site
  labels, inspection-due dates, warning window days, in-service/quarantined/
  retired lifecycle, due/overdue flags and site/type rollups; it has no
  confined-space records, space labels/types, identified/assessed/closed
  lifecycle or confined-space review history.
- ``pilot_scaffolding.py`` (A406) stores scaffolding structure/site/type
  labels, inspection-due dates, warning windows, erected/in_use/quarantined/
  dismantled lifecycle and due/rollup views; it has no confined-space records,
  space-type labels, identified/assessed/closed lifecycle or space audit
  history.
- ``pilot_inspections.py`` (A367) stores generic asset inspections with
  due/completed dates, results and overdue queries; ``pilot_toolbox_talks.py``
  (A398) stores talk records; ``pilot_equipment_hire.py`` (A394) and
  ``pilot_waste_manifests.py`` (A395) cover hire and waste domains. None
  stores tenant confined-space registries, space labels, identified/assessed/
  closed lifecycle, review-window flags or site/type/status rollups.
- ``pilot_maintenance_jobs.py`` (A318) / ``pilot_maintenance_windows.py``
  (A340) schedule jobs/windows; ``pilot_site_registry.py`` (A346),
  ``pilot_vehicle_registry.py`` (A358), ``pilot_tank_registry.py`` (A365),
  ``pilot_permits.py`` (A373) and ``pilot_incidents.py`` (A321) cover other
  asset/permit/incident domains. Repo-wide search found no confined-space /
  entry-permit / atmospheric-test capability and the suggested paths
  ``corridor_lifeline/pilot_confined_spaces.py`` and
  ``tests/test_pilot_confined_spaces.py`` were absent. No existing capability
  was found to extend or duplicate, so A408 adds ONE new standalone stdlib
  module + NEW synthetic tests without editing ``mining_server.py``,
  ``scripts/atlasiq``, OpenAPI or any other lane's files.

Honesty boundary (labels and caller-supplied values only; no real confined
space entry, inspection, certification or safety/compliance claim): records
are synthetic caller-supplied operational labels and a caller-supplied calendar
review-due date only. This module does not authorise or record confined-space
entry, does not issue entry permits, does not perform or schedule atmospheric
testing, gas monitoring, rescue planning, inspections or certification, does
not validate space types/suitability, does not provide safety, regulatory or
legal advice, does not assess compliance and makes no external call.
``space_label``, ``site_label`` and ``space_type_label`` are opaque bounded
labels; ``review_due_date`` is merely a caller-supplied YYYY-MM-DD label used
for deterministic local date arithmetic. Every public record carries
``record_source='caller_supplied_synthetic'``, ``labels_only=True``,
``entry_permit_verified=False``, ``inspection_performed=False``,
``real_inspection_certification_claimed=False``,
``safety_compliance_claimed=False``, ``regulatory_advice=False``,
``live_monitoring_feed=False`` and ``external_calls=0``. No customer, contact,
email, phone, address, licence, price, cost, currency, free-text note or
secret fields exist. **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only; synthetic/local use):
- Constants: ``SPACE_ID_PREFIX='csp_'``,
  ``SPACE_ID_PATTERN=r'^csp_[0-9a-f]{24}$'``,
  ``STATUSES=('identified','assessed','closed')``,
  ``ACTIVE_STATUSES=('identified','assessed')``,
  ``LEGAL_TRANSITIONS={'identified':('assessed',),'assessed':('closed',),
  'closed':()}``, ``EVENT_ACTIONS=('created','status_changed')``,
  ``RECORD_SOURCE='caller_supplied_synthetic'``,
  ``MAX_WARNING_WINDOW_DAYS=3650``,
  ``DEFAULT_MAX_SPACES_PER_TENANT=5000`` /
  ``HARD_MAX_SPACES_PER_TENANT=20000``, label/length/list bounds,
  ``REDACTED='[REDACTED]'``.
- ``PilotConfinedSpaceRegistry(path, *, now=None, id_generator=None,
  max_spaces_per_tenant=5000)`` (aliases ``PilotConfinedSpaceStore``,
  ``ConfinedSpaceRegistry``, ``ConfinedSpaceStore``) stores own-tenant records
  and append-only audit events in private SQLite tables
  ``pilot_confined_spaces`` and ``pilot_confined_space_events`` via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink/blocker
  paths rejected before touching parents; closed stores refuse work). Callers
  may pass an isolated test path or the existing private ``pilot.sqlite3``
  path for future coordinated wiring so existing backup/restore snapshots
  include both tables without adding a database file.
- ``create_space(tenant_id, *, space_label, site_label, space_type_label,
  review_due_date, warning_window_days, actor=None, at=None, space_id=None)``
  validates clean bounded UTF-8/control-free labels (trimmed display max 160
  chars; NFKC/whitespace/casefold matching keys; secret-like, email, phone and
  URL patterns rejected) for ``space_label``, ``site_label`` and
  ``space_type_label``; strict ``YYYY-MM-DD`` calendar date (``date`` object
  or strict string; no default invented) for ``review_due_date``;
  caller-supplied integer ``warning_window_days`` from 0 to
  ``MAX_WARNING_WINDOW_DAYS`` inclusive (no bool/float/string coercion);
  bounded actor (default ``system``; secret/PII-like actor text stored
  ``[REDACTED]``); injected clock or explicit aware ``at``; optional validated
  explicit ``space_id``. Extra keyword fields (price/cost/customer/contact/
  email/phone/licence/regulator/entry-permit/atmospheric/classification/
  certification/safety/compliance/tracking/etc.) are rejected with fixed
  secret-free errors. Creates an immutable ``identified`` record with
  generated ``csp_<24hex>`` id (optional deterministic
  ``id_generator(prefix)`` or validated explicit id; per-tenant total cap
  enforced transactionally; duplicate explicit id conflict no mutation),
  revision 1 and one ``created`` event atomically. Failures write neither
  record nor event. Public keys: ``space_id``, ``tenant_id``, ``space_label``,
  ``site_label``, ``space_type_label``, ``review_due_date``,
  ``warning_window_days``, ``status``, ``is_identified``, ``is_assessed``,
  ``is_closed``, ``evaluated_at``, ``evaluated_date``, ``days_until_due``,
  ``is_in_warning_window``, ``is_due``, ``is_overdue``, ``created_at``,
  ``created_by``, ``updated_at``, ``updated_by``, ``status_changed_at``,
  ``assessed_at``, ``closed_at``, ``revision``, ``record_source``,
  ``labels_only``, ``entry_permit_verified``, ``inspection_performed``,
  ``real_inspection_certification_claimed``, ``safety_compliance_claimed``,
  ``regulatory_advice``, ``live_monitoring_feed`` and ``external_calls``.
- Deterministic due evaluation at an explicit/injected aware instant (UTC
  calendar date ``evaluated_date``): ``days_until_due =
  (review_due_date - evaluated_date).days`` (negative when past due). Active
  statuses are ``identified`` and ``assessed``; ``closed`` is inactive.
  ``is_overdue = active and days_until_due < 0`` (strict: the due date itself
  is not overdue); ``is_in_warning_window = active and 0 <= days_until_due <=
  warning_window_days`` (inclusive both boundaries); ``is_due = active and
  days_until_due <= warning_window_days`` (warning window or overdue).
  Closed records always report all three flags False while retaining the
  deterministic integer ``days_until_due``. Flags use one resolved instant per
  query; reads accept explicit ``at`` and otherwise use the injected clock.
- Lifecycle: initial ``identified``; legal transitions only ``identified ->
  assessed`` and ``assessed -> closed``; ``closed`` is terminal.
  ``update_status(tenant_id, space_id, status, *, actor=None, at=None)`` plus
  convenience wrappers ``assess_space`` and ``close_space`` validate target
  status/actor/time, increment revision, update updated/status-change/assessed/
  closed metadata and append one ``status_changed`` event atomically;
  same-status or any other transition raises
  ``ConfinedSpaceStateError('Invalid confined space status transition')``
  status 409 with no mutation; missing/foreign ids raise generic
  ``ConfinedSpaceNotFoundError('Confined space not found')`` status 404.
  SQLite triggers reject DELETE and every UPDATE except legal status
  transitions preserving all identity/labels/review-date/window/created fields
  and incrementing revision by exactly one; event rows reject UPDATE/DELETE.
- Deterministic queries/history: ``get_space(tenant_id, space_id, *, at=None)``
  returns public record or None foreign/missing. ``list_spaces(tenant_id, *,
  status=None, space_type_label=None, site_label=None, due=None, overdue=None,
  limit=200, offset=0, at=None)`` returns
  ``{'items','count','evaluated_at','evaluated_date'}`` ordered ``created_at
  DESC, space_id ASC`` with validated optional status/label filters and
  boolean ``due``/``overdue`` filters, strict bounded pagination and all
  rows/flags evaluated at one resolved instant. ``due_spaces(tenant_id, *,
  include_overdue=True, limit=200, offset=0, at=None)`` returns active
  own-tenant records in the warning window plus (when ``include_overdue`` is
  True) overdue records, ordered ``review_due_date ASC, space_id ASC`` with
  the same envelope. ``rollups(tenant_id, *, at=None)`` (alias
  ``site_type_status_rollups``) returns deterministic counts:
  ``{'tenant_id','evaluated_at','evaluated_date','total','due','overdue',
  'in_warning_window','by_status': {'identified','assessed','closed'},
  'by_site': [{'site_label','total','identified','assessed','closed','due',
  'overdue'}, ...], 'by_type': [{'space_type_label','total','identified',
  'assessed','closed','due','overdue'}, ...]}`` with rollup entries sorted
  deterministically by normalized label then exact label. ``list_events(
  tenant_id, *, space_id=None, action=None, limit=200, offset=0)`` (aliases
  ``list_history``/``list_audit``) returns chronological own-tenant
  append-only audit events with fixed keys ``event_id``, ``tenant_id``,
  ``space_id``, ``action``, ``actor``, ``at``, ``detail`` (structural
  created/transition summary only, no raw input echo).
- Strict tenant isolation: every query/mutation filters by own ``tenant_id``;
  same ids/labels/statuses may exist independently across tenants; foreign/
  missing reads return None/empty/not-found generically. All validation/
  sensitive/notfound/conflict/state/limit/storage/clock/id-generator errors are
  fixed secret-free status/code messages and never echo raw inputs/labels/ids/
  paths. No network, email, buyer/supplier/regulator contact, GPS/telematics,
  entry permit, atmospheric/gas test, inspection/certification record, safety/
  compliance assessment, live monitoring feed, provider, deployment or
  external call occurs; synthetic data only.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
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

SPACES_TABLE = 'pilot_confined_spaces'
EVENTS_TABLE = 'pilot_confined_space_events'
SPACE_ID_PREFIX = 'csp_'
SPACE_ID_PATTERN = r'^csp_[0-9a-f]{24}$'
STATUSES = ('identified', 'assessed', 'closed')
ACTIVE_STATUSES = ('identified', 'assessed')
LEGAL_TRANSITIONS = {
    'identified': ('assessed',),
    'assessed': ('closed',),
    'closed': (),
}
EVENT_ACTIONS = ('created', 'status_changed')
RECORD_SOURCE = 'caller_supplied_synthetic'
MAX_WARNING_WINDOW_DAYS = 3650
DEFAULT_MAX_SPACES_PER_TENANT = 5000
HARD_MAX_SPACES_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'

_SPACE_ID_RE = re.compile(SPACE_ID_PATTERN)
_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)
_EMAIL_RE = re.compile(r'\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b')
_PHONE_RE = re.compile(r'(?:\+\d[\d\s().\-]{7,}\d|\b\d{9,}\b)')
_URL_RE = re.compile(r'(?i)\b(?:https?|ftp)://\S+')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_confined_spaces (
    tenant_id TEXT NOT NULL,
    space_id TEXT NOT NULL,
    space_label TEXT NOT NULL,
    space_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    space_type_label TEXT NOT NULL,
    space_type_key TEXT NOT NULL,
    review_due_date TEXT NOT NULL,
    warning_window_days INTEGER NOT NULL
        CHECK(warning_window_days >= 0 AND warning_window_days <= 3650),
    status TEXT NOT NULL CHECK(status IN ('identified','assessed','closed')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    assessed_at TEXT,
    closed_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, space_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_confined_spaces_tenant_created
    ON pilot_confined_spaces(tenant_id, created_at DESC, space_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_confined_spaces_tenant_due
    ON pilot_confined_spaces(tenant_id, status, review_due_date, space_id);
CREATE INDEX IF NOT EXISTS idx_pilot_confined_spaces_tenant_site
    ON pilot_confined_spaces(tenant_id, site_key);
CREATE INDEX IF NOT EXISTS idx_pilot_confined_spaces_tenant_type
    ON pilot_confined_spaces(tenant_id, space_type_key);
CREATE TABLE IF NOT EXISTS pilot_confined_space_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    space_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_confined_space_events_tenant
    ON pilot_confined_space_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_confined_spaces_no_delete
    BEFORE DELETE ON pilot_confined_spaces
    BEGIN SELECT RAISE(ABORT, 'pilot confined space records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_confined_spaces_immutable
    BEFORE UPDATE ON pilot_confined_spaces
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.space_id IS NOT OLD.space_id
      OR NEW.space_label IS NOT OLD.space_label
      OR NEW.space_key IS NOT OLD.space_key
      OR NEW.site_label IS NOT OLD.site_label
      OR NEW.site_key IS NOT OLD.site_key
      OR NEW.space_type_label IS NOT OLD.space_type_label
      OR NEW.space_type_key IS NOT OLD.space_type_key
      OR NEW.review_due_date IS NOT OLD.review_due_date
      OR NEW.warning_window_days IS NOT OLD.warning_window_days
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.status IS OLD.status
      OR NEW.revision != OLD.revision + 1
    BEGIN SELECT RAISE(ABORT, 'pilot confined space immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_confined_spaces_status_transition
    BEFORE UPDATE OF status ON pilot_confined_spaces
    WHEN NOT (
        (OLD.status = 'identified' AND NEW.status = 'assessed')
        OR (OLD.status = 'assessed' AND NEW.status = 'closed')
    )
    BEGIN SELECT RAISE(ABORT, 'pilot confined space invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_confined_space_events_no_update
    BEFORE UPDATE ON pilot_confined_space_events
    BEGIN SELECT RAISE(ABORT, 'pilot confined space events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_confined_space_events_no_delete
    BEFORE DELETE ON pilot_confined_space_events
    BEGIN SELECT RAISE(ABORT, 'pilot confined space events are append-only'); END;
"""


class ConfinedSpaceError(ValueError):
    """Fixed, secret-free confined space registry error base."""

    status = 400
    code = 'confined_space_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class ConfinedSpaceValidationError(ConfinedSpaceError):
    status = 422
    code = 'confined_space_validation_error'


class ConfinedSpaceSensitiveError(ConfinedSpaceValidationError):
    code = 'confined_space_sensitive_error'


class ConfinedSpaceNotFoundError(ConfinedSpaceError):
    status = 404
    code = 'confined_space_not_found'


class ConfinedSpaceConflictError(ConfinedSpaceError):
    status = 409
    code = 'confined_space_conflict'


class ConfinedSpaceStateError(ConfinedSpaceError):
    status = 409
    code = 'confined_space_state_error'


class ConfinedSpaceLimitError(ConfinedSpaceError):
    status = 409
    code = 'confined_space_limit_reached'


class ConfinedSpaceStorageError(ConfinedSpaceError):
    status = 503
    code = 'confined_space_storage_unavailable'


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
        raise ConfinedSpaceValidationError('A valid tenant_id is required')
    if _contains_sensitive(tenant_id):
        raise ConfinedSpaceSensitiveError(
            'tenant_id must not contain secret or personal data')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise ConfinedSpaceValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise ConfinedSpaceValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise ConfinedSpaceValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise ConfinedSpaceValidationError(
            f'{label} must be at most {max_chars} characters')
    if _contains_sensitive(cleaned):
        raise ConfinedSpaceSensitiveError(
            label + ' must not contain secret or personal data')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key or len(key) > max_chars:
        raise ConfinedSpaceValidationError(label + ' is invalid')
    return cleaned, key


def _clean_space_id(value):
    if (not isinstance(value, str)
            or _SPACE_ID_RE.fullmatch(value) is None):
        raise ConfinedSpaceValidationError('space_id is invalid')
    return value


def _clean_date(value, label):
    if isinstance(value, datetime):
        raise ConfinedSpaceValidationError(
            label + ' must be a YYYY-MM-DD calendar date')
    if isinstance(value, date):
        parsed = value
    elif isinstance(value, str):
        if _DATE_RE.fullmatch(value) is None:
            raise ConfinedSpaceValidationError(
                label + ' must be a YYYY-MM-DD calendar date')
        try:
            parsed = date.fromisoformat(value)
        except (ValueError, TypeError, OverflowError):
            raise ConfinedSpaceValidationError(
                label + ' must be a YYYY-MM-DD calendar date') from None
    else:
        raise ConfinedSpaceValidationError(
            label + ' must be a YYYY-MM-DD calendar date')
    return parsed.isoformat()


def _clean_warning_window(value):
    if (type(value) is not int
            or not 0 <= value <= MAX_WARNING_WINDOW_DAYS):
        raise ConfinedSpaceValidationError(
            'warning_window_days must be an integer from 0 to '
            f'{MAX_WARNING_WINDOW_DAYS}')
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise ConfinedSpaceValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise ConfinedSpaceValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise ConfinedSpaceValidationError('actor is invalid')
    if _contains_sensitive(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise ConfinedSpaceValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise ConfinedSpaceValidationError(
                label + ' must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise ConfinedSpaceValidationError(
                label + ' must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise ConfinedSpaceValidationError(
                label + ' must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise ConfinedSpaceValidationError(
                label + ' must be a timezone-aware timestamp') from None
    else:
        raise ConfinedSpaceValidationError(
            label + ' must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ConfinedSpaceValidationError(
            label + ' must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ConfinedSpaceValidationError(
            label + ' must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise ConfinedSpaceValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise ConfinedSpaceValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise ConfinedSpaceValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _clean_action_filter(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise ConfinedSpaceValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_bool_filter(value, label):
    if type(value) is not bool:
        raise ConfinedSpaceValidationError(label + ' must be a boolean')
    return value


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), allow_nan=False,
        ensure_ascii=False)


class PilotConfinedSpaceRegistry:
    """Private SQLite-backed tenant confined space registry + history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_spaces_per_tenant=DEFAULT_MAX_SPACES_PER_TENANT):
        if now is not None and not callable(now):
            raise ConfinedSpaceValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise ConfinedSpaceValidationError(
                'id_generator must be callable')
        if (type(max_spaces_per_tenant) is not int
                or not 1 <= max_spaces_per_tenant
                <= HARD_MAX_SPACES_PER_TENANT):
            raise ConfinedSpaceValidationError(
                'max_spaces_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_SPACES_PER_TENANT}')
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_spaces_per_tenant = max_spaces_per_tenant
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
                ':memory:' if self._memory else str(self.path), timeout=5,
                check_same_thread=False)
            if not self._memory:
                os.chmod(self.path, 0o600)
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
            raise ConfinedSpaceStorageError(
                'Confined space registry storage unavailable') from None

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
            raise ConfinedSpaceStorageError(
                'Confined space registry storage unavailable')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _clock_instant(self):
        try:
            value = self._now()
        except Exception:
            raise ConfinedSpaceValidationError(
                'Confined space registry clock is invalid') from None
        try:
            return _coerce_instant(
                value, 'Confined space registry clock is invalid')
        except ConfinedSpaceValidationError:
            raise ConfinedSpaceValidationError(
                'Confined space registry clock is invalid') from None

    def _resolve_at(self, at):
        if at is not None:
            return _coerce_instant(
                at, 'at must be a timezone-aware timestamp')
        return self._clock_instant()

    def _new_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = SPACE_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(SPACE_ID_PREFIX)
                except Exception:
                    raise ConfinedSpaceValidationError(
                        'Confined space id generator is invalid') from None
                if (not isinstance(candidate, str)
                        or _SPACE_ID_RE.fullmatch(candidate) is None):
                    raise ConfinedSpaceValidationError(
                        'Confined space id generator is invalid')
            existing = self._db.execute(
                'SELECT 1 FROM pilot_confined_spaces'
                ' WHERE tenant_id=? AND space_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise ConfinedSpaceStorageError(
            'Could not allocate confined space id')

    def _fetch_locked(self, tenant_id, space_id):
        try:
            return self._db.execute(
                'SELECT * FROM pilot_confined_spaces'
                ' WHERE tenant_id=? AND space_id=?',
                (tenant_id, space_id)).fetchone()
        except sqlite3.Error:
            raise ConfinedSpaceStorageError(
                'Confined space registry storage unavailable') from None

    @staticmethod
    def _public(row, instant):
        status = row['status']
        active = status in ACTIVE_STATUSES
        due_date = date.fromisoformat(row['review_due_date'])
        today = instant.date()
        days_until_due = (due_date - today).days
        warning_window = int(row['warning_window_days'])
        in_warning = active and 0 <= days_until_due <= warning_window
        overdue = active and days_until_due < 0
        due = active and days_until_due <= warning_window
        return {
            'space_id': row['space_id'],
            'tenant_id': row['tenant_id'],
            'space_label': row['space_label'],
            'site_label': row['site_label'],
            'space_type_label': row['space_type_label'],
            'review_due_date': row['review_due_date'],
            'warning_window_days': warning_window,
            'status': status,
            'is_identified': status == 'identified',
            'is_assessed': status == 'assessed',
            'is_closed': status == 'closed',
            'evaluated_at': _iso(instant),
            'evaluated_date': today.isoformat(),
            'days_until_due': days_until_due,
            'is_in_warning_window': in_warning,
            'is_due': due,
            'is_overdue': overdue,
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'assessed_at': row['assessed_at'],
            'closed_at': row['closed_at'],
            'revision': int(row['revision']),
            'record_source': RECORD_SOURCE,
            'labels_only': True,
            'entry_permit_verified': False,
            'inspection_performed': False,
            'real_inspection_certification_claimed': False,
            'safety_compliance_claimed': False,
            'regulatory_advice': False,
            'live_monitoring_feed': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise ConfinedSpaceStorageError(
                'Confined space registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise ConfinedSpaceStorageError(
                'Confined space registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'space_id': row['space_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, space_id, action, actor, at,
                             detail):
        try:
            self._db.execute(
                'INSERT INTO pilot_confined_space_events('
                'tenant_id, space_id, action, actor, at, detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, space_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise ConfinedSpaceStorageError(
                'Confined space registry storage unavailable') from None

    def create_space(
            self, tenant_id, *, space_label, site_label, space_type_label,
            review_due_date, warning_window_days, actor=None, at=None,
            space_id=None, **extra):
        """Create one caller-supplied synthetic confined space record."""
        if extra:
            raise ConfinedSpaceValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        space_display, space_key = _clean_label(space_label, 'space_label')
        site_display, site_key = _clean_label(site_label, 'site_label')
        type_display, type_key = _clean_label(
            space_type_label, 'space_type_label')
        due_date = _clean_date(review_due_date, 'review_due_date')
        warning_window = _clean_warning_window(warning_window_days)
        actor = _clean_actor(actor)
        if space_id is not None:
            space_id = _clean_space_id(space_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                count_row = self._db.execute(
                    'SELECT COUNT(*) FROM pilot_confined_spaces'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                if int(count_row[0]) + 1 > self.max_spaces_per_tenant:
                    raise ConfinedSpaceLimitError(
                        'Confined space record limit reached for this tenant')
                if space_id is None:
                    sid = self._new_id_locked(tenant_id)
                else:
                    if self._fetch_locked(tenant_id, space_id) is not None:
                        raise ConfinedSpaceConflictError(
                            'Confined space id already exists')
                    sid = space_id
                self._db.execute(
                    'INSERT INTO pilot_confined_spaces('
                    'tenant_id, space_id, space_label, space_key, site_label,'
                    ' site_key, space_type_label, space_type_key,'
                    ' review_due_date, warning_window_days, status, created_at,'
                    ' created_by, updated_at, updated_by, status_changed_at,'
                    ' assessed_at, closed_at, revision)'
                    " VALUES(?,?,?,?,?,?,?,?,?,?,'identified',?,?,?,?,?,"
                    'NULL,NULL,1)',
                    (tenant_id, sid, space_display, space_key, site_display,
                     site_key, type_display, type_key, due_date,
                     warning_window, stamp, actor, stamp, actor, stamp))
                self._append_event_locked(
                    tenant_id, sid, 'created', actor, stamp, {
                        'space_label': space_display,
                        'site_label': site_display,
                        'space_type_label': type_display,
                        'review_due_date': due_date,
                        'warning_window_days': warning_window,
                        'status': 'identified',
                        'revision': 1,
                        'record_source': RECORD_SOURCE,
                        'labels_only': True,
                        'entry_permit_verified': False,
                        'inspection_performed': False,
                        'real_inspection_certification_claimed': False,
                        'safety_compliance_claimed': False,
                        'regulatory_advice': False,
                        'live_monitoring_feed': False,
                        'external_calls': 0,
                    })
                row = self._fetch_locked(tenant_id, sid)
                self._db.commit()
            except ConfinedSpaceError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise ConfinedSpaceStorageError(
                    'Confined space registry storage unavailable') from None
            if row is None:
                raise ConfinedSpaceStorageError(
                    'Confined space registry storage unavailable')
            return self._public(row, moment)

    def get_space(self, tenant_id, space_id, *, at=None):
        """Return one own-tenant public record or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        space_id = _clean_space_id(space_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            row = self._fetch_locked(tenant_id, space_id)
            return None if row is None else self._public(row, moment)

    def update_status(self, tenant_id, space_id, status, *, actor=None,
                      at=None):
        """Apply one legal status transition and append an audit event."""
        tenant_id = _clean_tenant_id(tenant_id)
        space_id = _clean_space_id(space_id)
        new_status = _clean_status_filter(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, space_id)
                if row is None:
                    raise ConfinedSpaceNotFoundError(
                        'Confined space not found')
                old_status = row['status']
                if new_status not in LEGAL_TRANSITIONS[old_status]:
                    raise ConfinedSpaceStateError(
                        'Invalid confined space status transition')
                revision = int(row['revision']) + 1
                assessed_at = (
                    stamp if new_status == 'assessed'
                    else row['assessed_at'])
                closed_at = (
                    stamp if new_status == 'closed' else row['closed_at'])
                self._db.execute(
                    'UPDATE pilot_confined_spaces SET status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' assessed_at=?, closed_at=?'
                    ' WHERE tenant_id=? AND space_id=? AND status=?',
                    (new_status, revision, stamp, actor, stamp, assessed_at,
                     closed_at, tenant_id, space_id, old_status))
                self._append_event_locked(
                    tenant_id, space_id, 'status_changed', actor, stamp, {
                        'from_status': old_status,
                        'to_status': new_status,
                        'revision': revision,
                    })
                row = self._fetch_locked(tenant_id, space_id)
                self._db.commit()
            except ConfinedSpaceError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise ConfinedSpaceStorageError(
                    'Confined space registry storage unavailable') from None
            if row is None:
                raise ConfinedSpaceStorageError(
                    'Confined space registry storage unavailable')
            return self._public(row, moment)

    def assess_space(self, tenant_id, space_id, *, actor=None, at=None):
        return self.update_status(
            tenant_id, space_id, 'assessed', actor=actor, at=at)

    def close_space(self, tenant_id, space_id, *, actor=None, at=None):
        return self.update_status(
            tenant_id, space_id, 'closed', actor=actor, at=at)

    def list_spaces(
            self, tenant_id, *, status=None, space_type_label=None,
            site_label=None, due=None, overdue=None,
            limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """List own-tenant confined space records deterministically."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        type_key = None
        if space_type_label is not None:
            _display, type_key = _clean_label(
                space_type_label, 'space_type_label')
        site_key = None
        if site_label is not None:
            _display, site_key = _clean_label(site_label, 'site_label')
        if due is not None:
            due = _clean_bool_filter(due, 'due')
        if overdue is not None:
            overdue = _clean_bool_filter(overdue, 'overdue')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if type_key is not None:
            clauses.append('space_type_key=?')
            params.append(type_key)
        if site_key is not None:
            clauses.append('site_key=?')
            params.append(site_key)
        query = (
            'SELECT * FROM pilot_confined_spaces WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY created_at DESC, space_id ASC')
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise ConfinedSpaceStorageError(
                    'Confined space registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]
            if due is not None:
                items = [item for item in items if item['is_due'] is due]
            if overdue is not None:
                items = [item for item in items
                         if item['is_overdue'] is overdue]
            page = items[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': _iso(moment),
                'evaluated_date': moment.date().isoformat(),
            }

    def due_spaces(self, tenant_id, *, include_overdue=True,
                   limit=DEFAULT_LIST_LIMIT, offset=0, at=None):
        """Return active own-tenant records due within warning or overdue."""
        tenant_id = _clean_tenant_id(tenant_id)
        include_overdue = _clean_bool_filter(include_overdue,
                                             'include_overdue')
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            try:
                rows = self._db.execute(
                    'SELECT * FROM pilot_confined_spaces'
                    ' WHERE tenant_id=? AND status IN (?,?)',
                    (tenant_id, 'identified', 'assessed')).fetchall()
            except sqlite3.Error:
                raise ConfinedSpaceStorageError(
                    'Confined space registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]
            items = [
                item for item in items
                if item['is_in_warning_window']
                or (include_overdue and item['is_overdue'])]
            items.sort(key=lambda item: (
                date.fromisoformat(item['review_due_date']),
                item['space_id']))
            page = items[offset:offset + limit]
            return {
                'items': page,
                'count': len(page),
                'evaluated_at': _iso(moment),
                'evaluated_date': moment.date().isoformat(),
            }

    def rollups(self, tenant_id, *, at=None):
        """Return deterministic own-tenant site/type/status due rollups."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_at(at)
            try:
                rows = self._db.execute(
                    'SELECT * FROM pilot_confined_spaces WHERE tenant_id=?',
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise ConfinedSpaceStorageError(
                    'Confined space registry storage unavailable') from None
            items = [self._public(row, moment) for row in rows]

        by_status = {name: 0 for name in STATUSES}
        site_buckets = {}
        type_buckets = {}
        total_due = 0
        total_overdue = 0
        total_warning = 0
        for item in items:
            status = item['status']
            by_status[status] += 1
            if item['is_due']:
                total_due += 1
            if item['is_overdue']:
                total_overdue += 1
            if item['is_in_warning_window']:
                total_warning += 1
            for buckets, label_name, label in (
                    (site_buckets, 'site_label', item['site_label']),
                    (type_buckets, 'space_type_label',
                     item['space_type_label'])):
                bucket = buckets.get(label)
                if bucket is None:
                    bucket = {
                        label_name: label,
                        'total': 0,
                        'identified': 0,
                        'assessed': 0,
                        'closed': 0,
                        'due': 0,
                        'overdue': 0,
                    }
                    buckets[label] = bucket
                bucket['total'] += 1
                bucket[status] += 1
                if item['is_due']:
                    bucket['due'] += 1
                if item['is_overdue']:
                    bucket['overdue'] += 1

        def ordered(buckets, label_name):
            return [
                dict(bucket) for bucket in sorted(
                    buckets.values(),
                    key=lambda item: (item[label_name].casefold(),
                                      item[label_name]))
            ]

        return {
            'tenant_id': tenant_id,
            'evaluated_at': _iso(moment),
            'evaluated_date': moment.date().isoformat(),
            'total': len(items),
            'due': total_due,
            'overdue': total_overdue,
            'in_warning_window': total_warning,
            'by_status': by_status,
            'by_site': ordered(site_buckets, 'site_label'),
            'by_type': ordered(type_buckets, 'space_type_label'),
        }

    site_type_status_rollups = rollups

    def list_events(self, tenant_id, *, space_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only confined-space history."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if space_id is not None:
            clauses.append('space_id=?')
            params.append(_clean_space_id(space_id))
        if action is not None:
            clauses.append('action=?')
            params.append(_clean_action_filter(action))
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            'SELECT * FROM pilot_confined_space_events WHERE '
            + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise ConfinedSpaceStorageError(
                    'Confined space registry storage unavailable') from None
            return [self._event_record(row) for row in rows]

    list_history = list_events
    list_audit = list_events


PilotConfinedSpaceStore = PilotConfinedSpaceRegistry
ConfinedSpaceRegistry = PilotConfinedSpaceRegistry
ConfinedSpaceStore = PilotConfinedSpaceRegistry

__all__ = [
    'SPACES_TABLE',
    'EVENTS_TABLE',
    'SPACE_ID_PREFIX',
    'SPACE_ID_PATTERN',
    'STATUSES',
    'ACTIVE_STATUSES',
    'LEGAL_TRANSITIONS',
    'EVENT_ACTIONS',
    'RECORD_SOURCE',
    'MAX_WARNING_WINDOW_DAYS',
    'DEFAULT_MAX_SPACES_PER_TENANT',
    'HARD_MAX_SPACES_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_ACTOR_CHARS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'ConfinedSpaceError',
    'ConfinedSpaceValidationError',
    'ConfinedSpaceSensitiveError',
    'ConfinedSpaceNotFoundError',
    'ConfinedSpaceConflictError',
    'ConfinedSpaceStateError',
    'ConfinedSpaceLimitError',
    'ConfinedSpaceStorageError',
    'PilotConfinedSpaceRegistry',
    'PilotConfinedSpaceStore',
    'ConfinedSpaceRegistry',
    'ConfinedSpaceStore',
]

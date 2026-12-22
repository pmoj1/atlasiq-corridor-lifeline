"""Tenant-scoped pilot toolbox talk registry backend (A398, stdlib only).

Audit of related pilot modules before adding this module (2026-12-22):
- ``pilot_training_records.py`` (A383) stores person/course/issuer training
  label records with issue/expiry dates, renewal and active/suspended/expired/
  revoked lifecycle; it has no toolbox talks, site/topic/presenter-role labels,
  scheduled/held/cancelled lifecycle, attendee count or follow-up action labels.
- ``pilot_inspections.py`` (A367) stores generic asset inspections with
  due/completed/next-due dates and pass/fail results; ``pilot_permits.py``
  (A373) stores permit records/dates/status; neither is a toolbox talk log.
- ``pilot_shift_handovers.py`` (A382) stores operator shift handover narrative/
  risks/fuel notes and acknowledgement flow; ``pilot_shift_roster.py`` (A371)
  stores roster shifts/hours; neither stores toolbox talks, topics, attendee
  counts or follow-up actions.
- ``pilot_site_access_passes.py`` (A392) stores site access passes with
  holder-role/pass-type labels, validity instants and entry/exit events; it has
  no toolbox talks, scheduled/held lifecycle, attendee count or action labels.
- ``pilot_incidents.py`` (A321), ``pilot_incident_downtime.py`` (A376),
  ``pilot_dangerous_goods.py`` (A389), ``pilot_load_restraint.py`` (A390),
  ``pilot_waste_manifests.py`` (A395), ``pilot_chain_of_responsibility.py``
  (A391) and ``pilot_journey_plans.py`` (A388) cover other domains; none stores
  tenant toolbox talk records, attendee counts or follow-up action labels.
- Repo-wide search found no toolbox-talk capability and both new paths
  ``corridor_lifeline/pilot_toolbox_talks.py`` and
  ``tests/test_pilot_toolbox_talks.py`` were free. This module adds ONE new
  standalone stdlib module + NEW tests only; it edits no existing file
  (including ``mining_server.py``, scripts or OpenAPI) and duplicates no
  training/inspection/permit/shift/site-access logic.

Honesty boundary (labels and caller-supplied values only):
- Every stored identifier is an opaque caller-supplied label: site label,
  toolbox topic label, presenter **role** label only, and bounded follow-up
  action labels. No presenter name, person label, attendee identity, email,
  phone number, address, licence, customer, contact, price/cost/currency,
  free-text notes, secrets or personal data exist.
- ``attendee_count`` is a caller-supplied non-negative integer total only; no
  attendee identities, sign-in records, signatures or biometric/identity
  verification are stored. ``attendance_verified=False`` is explicit.
- Lifecycle is ``scheduled -> held`` or ``scheduled -> cancelled`` only;
  ``held`` and ``cancelled`` are terminal. Records are immutable except that
  legal transition; no delete/reopen/edit-content API exists.
- Every public record carries ``record_source='caller_supplied_synthetic'``,
  ``labels_only=True``, ``personal_data_stored=False``,
  ``attendance_verified=False``, ``legal_safety_compliance_claimed=False``,
  fixed ``label_only_notice`` and ``external_calls=0``. This is **not**
  evidence that a real toolbox talk occurred, that anyone attended, or that
  any legal/safety/regulatory training requirement was met or certified.
- No network, email, buyer/contact outreach, provider, GPS/telematics,
  deployment or other external call occurs. Synthetic local fixtures only;
  **NOT YET READY FOR PILOTS** retained.

Public contract (stdlib only):
- Constants: ``TALKS_TABLE='pilot_toolbox_talks'``,
  ``EVENTS_TABLE='pilot_toolbox_talk_events'``, ``TALK_ID_PREFIX='tbt_'``,
  ``TALK_ID_PATTERN=r'^tbt_[0-9a-f]{24}$'``,
  ``STATUSES=('scheduled','held','cancelled')``,
  ``LEGAL_TRANSITIONS={'scheduled':('held','cancelled'),'held':(),
  'cancelled':()}``, ``EVENT_ACTIONS=('created','status_changed')``,
  ``RECORD_SOURCE='caller_supplied_synthetic'``, ``DEFAULT_MAX_TALKS_PER_TENANT
  =1000``, ``HARD_MAX_TALKS_PER_TENANT=5000``, ``MAX_LABEL_CHARS=160``,
  ``MAX_ATTENDEE_COUNT=100000``, ``MAX_FOLLOW_UP_ACTIONS=20``,
  ``DEFAULT_LIST_LIMIT=200``, ``MAX_LIST_LIMIT=500``, ``MAX_LIST_OFFSET=100000``,
  fixed ``LABEL_ONLY_NOTICE`` and ``REDACTED='[REDACTED]'``.
- ``PilotToolboxTalkRegistry(path, *, now=None, id_generator=None,
  max_talks_per_tenant=1000)`` (aliases ``PilotToolboxTalkStore``,
  ``ToolboxTalkRegistry``, ``ToolboxTalkStore``) uses private SQLite tables
  ``pilot_toolbox_talks`` and append-only ``pilot_toolbox_talk_events`` via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager/idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse work). Callers may
  pass the existing private ``pilot.sqlite3`` path for future coordinated
  wiring so existing backup/restore snapshots include both tables without
  adding a database file.
- ``schedule_talk(tenant_id, *, site_label, topic_label, presenter_role_label,
  scheduled_for, attendee_count, follow_up_actions=None, actor=None, at=None,
  talk_id=None, **extra)`` (alias ``create_talk``) rejects unsupported extra
  fields (contact/price/person fields etc.) with a fixed error; validates
  bounded secret/PII-free opaque labels (site/topic/presenter-role and each
  follow-up action label <= 160 chars, trimmed, NFKC/whitespace/casefold
  filter keys; email/URL/phone/long-digit identifier and secret-like text
  rejected), an aware UTC ``scheduled_for`` timestamp (aware datetime/ISO-8601
  with offset or Z/finite epoch seconds normalized UTC microseconds),
  ``attendee_count`` integer 0..100000 (boolean/float/negative rejected),
  optional list/tuple of at most 20 follow-up action labels, bounded actor
  (default ``system``; secret/PII-like actor text stored ``[REDACTED]``),
  injected clock or explicit aware ``at``, and an optional explicit
  ``talk_id`` matching ``tbt_<24 lowercase hex>``. Creates an immutable
  ``scheduled`` revision-1 record and one ``created`` event atomically,
  enforcing per-tenant cap default 1000 / hard 5000; duplicate explicit id in
  the same tenant raises ``ToolboxTalkConflictError`` no write; same
  ids/labels may exist independently in another tenant. Generated ids use
  ``secrets.token_hex(12)`` or optional deterministic ``id_generator(prefix)``
  with bounded collision retry.
- ``update_status(tenant_id, talk_id, status, *, actor=None, at=None,
  **extra)`` plus ``mark_held`` (aliases ``hold_talk``/``record_held``) and
  ``cancel_talk`` (alias ``mark_cancelled``) accept only legal own-tenant
  transitions ``scheduled -> held`` and ``scheduled -> cancelled``; held/
  cancelled are terminal. Same/illegal transitions raise fixed
  ``ToolboxTalkStateError`` status 409 with no mutation; transition time must
  not precede the previous updated timestamp (fixed state error). Legal
  transitions increment revision, update updated/status-change metadata plus
  held or cancelled metadata, and append one ``status_changed`` event
  atomically. Missing/foreign ids raise generic
  ``ToolboxTalkNotFoundError('Toolbox talk not found')``. SQLite triggers
  reject DELETE and every UPDATE except legal transitions preserving immutable
  identity/content/created fields, requiring revision +1 and valid status
  metadata; event rows reject UPDATE/DELETE.
- Read-only queries: ``get_talk(tenant_id, talk_id)`` returns one own-tenant
  public record or None foreign/missing; ``list_talks(tenant_id, *, status=None,
  site_label=None, topic_label=None, presenter_role_label=None, limit=200,
  offset=0)`` returns ``{'items','count'}`` ordered ``scheduled_for ASC,
  talk_id ASC`` with validated optional normalized label/status filters and
  strict pagination (limit 1..500, offset 0..100000); ``status_summary(
  tenant_id)`` returns deterministic own-tenant total/scheduled/held/cancelled
  counts; ``list_events(tenant_id, *, talk_id=None, action=None, limit=200,
  offset=0)`` (aliases ``list_history``/``list_audit``) returns chronological
  append-only audit events with fixed keys
  ``event_id, tenant_id, talk_id, action, actor, at, detail`` and strict
  filters/pagination.
- Public record keys: ``talk_id, tenant_id, site_label, topic_label,
  presenter_role_label, scheduled_for, attendee_count, follow_up_actions,
  follow_up_action_count, status, is_scheduled, is_held, is_cancelled,
  created_by, created_at, updated_by, updated_at, status_changed_by,
  status_changed_at, held_by, held_at, cancelled_by, cancelled_at, revision,
  record_source, labels_only, personal_data_stored, attendance_verified,
  legal_safety_compliance_claimed, label_only_notice, external_calls``.
- Validation/sensitive/not-found/conflict/state/limit/storage/clock/id-generator
  errors are fixed secret-free subclasses with status/code attributes and never
  echo raw inputs, labels, ids, secrets, timestamps or storage paths. No
  logging, network, email, provider, deployment or external calls exist.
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

TALKS_TABLE = 'pilot_toolbox_talks'
EVENTS_TABLE = 'pilot_toolbox_talk_events'
TALK_ID_PREFIX = 'tbt_'
TALK_ID_PATTERN = r'^tbt_[0-9a-f]{24}$'
_TALK_ID_RE = re.compile(TALK_ID_PATTERN)
STATUSES = ('scheduled', 'held', 'cancelled')
LEGAL_TRANSITIONS = {
    'scheduled': ('held', 'cancelled'),
    'held': (),
    'cancelled': (),
}
EVENT_ACTIONS = ('created', 'status_changed')
RECORD_SOURCE = 'caller_supplied_synthetic'
LABEL_ONLY_NOTICE = (
    'Synthetic label-only toolbox talk records; not evidence that a real '
    'toolbox talk occurred, that anyone attended, or that any legal, safety '
    'or regulatory training requirement was met or certified.'
)
DEFAULT_MAX_TALKS_PER_TENANT = 1000
HARD_MAX_TALKS_PER_TENANT = 5000
MAX_TENANT_ID_LENGTH = 200
MAX_TALK_ID_LENGTH = 64
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
MAX_ATTENDEE_COUNT = 100000
MAX_FOLLOW_UP_ACTIONS = 20
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'

_SECRET_TEXT = re.compile(
    r'(?i)(?:'
    r'\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|'
    r'signature)\s*[:=]'
    r'|^\s*bearer\s+\S+'
    r'|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)='
    r'|pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
    r')'
)
_PII_TEXT = re.compile(
    r'(?i)(?:'
    r'[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}'
    r'|https?://|www\.'
    r'|(?<!\d)(?=(?:\D*\d){9,})[+]?\d[\d(). -]{7,}\d'
    r')'
)

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {TALKS_TABLE} (
    tenant_id TEXT NOT NULL,
    talk_id TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    topic_label TEXT NOT NULL,
    topic_key TEXT NOT NULL,
    presenter_role_label TEXT NOT NULL,
    presenter_role_key TEXT NOT NULL,
    scheduled_for TEXT NOT NULL,
    attendee_count INTEGER NOT NULL CHECK(
        attendee_count >= 0 AND attendee_count <= {MAX_ATTENDEE_COUNT}),
    follow_up_actions TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('scheduled','held','cancelled')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status_changed_by TEXT,
    status_changed_at TEXT,
    held_by TEXT,
    held_at TEXT,
    cancelled_by TEXT,
    cancelled_at TEXT,
    PRIMARY KEY(tenant_id, talk_id),
    CHECK(
        (status = 'scheduled'
         AND held_by IS NULL AND held_at IS NULL
         AND cancelled_by IS NULL AND cancelled_at IS NULL)
        OR (status = 'held'
            AND held_by IS NOT NULL AND held_at IS NOT NULL
            AND cancelled_by IS NULL AND cancelled_at IS NULL)
        OR (status = 'cancelled'
            AND cancelled_by IS NOT NULL AND cancelled_at IS NOT NULL
            AND held_by IS NULL AND held_at IS NULL)
    )
);
CREATE INDEX IF NOT EXISTS idx_pilot_toolbox_talks_tenant_time
    ON {TALKS_TABLE}(tenant_id, scheduled_for ASC, talk_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_toolbox_talks_tenant_status
    ON {TALKS_TABLE}(tenant_id, status, scheduled_for ASC, talk_id ASC);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    talk_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_toolbox_talk_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_toolbox_talks_no_delete
    BEFORE DELETE ON {TALKS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot toolbox talks are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_toolbox_talks_immutable
    BEFORE UPDATE ON {TALKS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.talk_id IS NOT OLD.talk_id
      OR NEW.site_label IS NOT OLD.site_label
      OR NEW.site_key IS NOT OLD.site_key
      OR NEW.topic_label IS NOT OLD.topic_label
      OR NEW.topic_key IS NOT OLD.topic_key
      OR NEW.presenter_role_label IS NOT OLD.presenter_role_label
      OR NEW.presenter_role_key IS NOT OLD.presenter_role_key
      OR NEW.scheduled_for IS NOT OLD.scheduled_for
      OR NEW.attendee_count IS NOT OLD.attendee_count
      OR NEW.follow_up_actions IS NOT OLD.follow_up_actions
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.revision <= OLD.revision
    BEGIN SELECT RAISE(ABORT, 'pilot toolbox talk immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_toolbox_talks_status_transition
    BEFORE UPDATE OF status ON {TALKS_TABLE}
    WHEN NEW.status IS NOT OLD.status
      AND NOT (OLD.status = 'scheduled'
               AND NEW.status IN ('held','cancelled'))
    BEGIN SELECT RAISE(ABORT, 'pilot toolbox talk invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_toolbox_talks_status_metadata
    BEFORE UPDATE ON {TALKS_TABLE}
    WHEN (NEW.status = OLD.status AND (
            NEW.revision IS NOT OLD.revision
            OR NEW.updated_by IS NOT OLD.updated_by
            OR NEW.updated_at IS NOT OLD.updated_at
            OR NEW.status_changed_by IS NOT OLD.status_changed_by
            OR NEW.status_changed_at IS NOT OLD.status_changed_at
            OR NEW.held_by IS NOT OLD.held_by
            OR NEW.held_at IS NOT OLD.held_at
            OR NEW.cancelled_by IS NOT OLD.cancelled_by
            OR NEW.cancelled_at IS NOT OLD.cancelled_at))
      OR (NEW.status <> OLD.status AND (
            NEW.revision <> OLD.revision + 1
            OR NEW.updated_by IS NULL
            OR NEW.updated_at IS NULL
            OR NEW.status_changed_by IS NULL
            OR NEW.status_changed_at IS NULL
            OR NEW.created_by IS NOT OLD.created_by
            OR NEW.created_at IS NOT OLD.created_at
            OR (NEW.status = 'held' AND (
                NEW.held_by IS NULL OR NEW.held_at IS NULL
                OR NEW.cancelled_by IS NOT NULL
                OR NEW.cancelled_at IS NOT NULL))
            OR (NEW.status = 'cancelled' AND (
                NEW.cancelled_by IS NULL OR NEW.cancelled_at IS NULL
                OR NEW.held_by IS NOT NULL OR NEW.held_at IS NOT NULL))))
    BEGIN SELECT RAISE(ABORT, 'pilot toolbox talk status metadata is invalid'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_toolbox_talk_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot toolbox talk events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_toolbox_talk_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot toolbox talk events are append-only'); END;
"""


class ToolboxTalkError(ValueError):
    """Fixed, secret-free toolbox-talk-registry error base."""

    status = 400
    code = 'toolbox_talk_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class ToolboxTalkValidationError(ToolboxTalkError):
    status = 422
    code = 'toolbox_talk_validation_error'


class ToolboxTalkSensitiveError(ToolboxTalkValidationError):
    code = 'toolbox_talk_sensitive_error'


class ToolboxTalkNotFoundError(ToolboxTalkError):
    status = 404
    code = 'toolbox_talk_not_found'


class ToolboxTalkConflictError(ToolboxTalkError):
    status = 409
    code = 'toolbox_talk_conflict'


class ToolboxTalkStateError(ToolboxTalkError):
    status = 409
    code = 'toolbox_talk_state_error'


class ToolboxTalkLimitError(ToolboxTalkError):
    status = 409
    code = 'toolbox_talk_limit_error'


class ToolboxTalkStorageError(ToolboxTalkError):
    status = 503
    code = 'toolbox_talk_storage_unavailable'


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _contains_sensitive(value):
    return bool(_SECRET_TEXT.search(value) or _PII_TEXT.search(value))


def _clean_tenant_id(tenant_id):
    if (
        not isinstance(tenant_id, str)
        or not tenant_id
        or len(tenant_id) > MAX_TENANT_ID_LENGTH
        or tenant_id != tenant_id.strip()
        or any(
            ord(char) < 32 or ord(char) == 127 or char.isspace()
            for char in tenant_id
        )
        or _contains_sensitive(tenant_id)
    ):
        raise ToolboxTalkValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_talk_id(talk_id):
    if (
        not isinstance(talk_id, str)
        or not talk_id
        or len(talk_id) > MAX_TALK_ID_LENGTH
        or talk_id != talk_id.strip()
        or _has_control(talk_id)
        or _TALK_ID_RE.fullmatch(talk_id) is None
    ):
        raise ToolboxTalkValidationError('Toolbox talk id is invalid')
    return talk_id


def _label_key(value):
    normalized = unicodedata.normalize('NFKC', value)
    return ' '.join(normalized.split()).casefold()


def _clean_label(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ToolboxTalkValidationError(f'{field} is required')
    if not _valid_utf8(value) or _has_control(value):
        raise ToolboxTalkValidationError(f'{field} is invalid')
    cleaned = value.strip()
    if len(cleaned) > MAX_LABEL_CHARS:
        raise ToolboxTalkValidationError(
            f'{field} must be at most {MAX_LABEL_CHARS} characters')
    if _contains_sensitive(cleaned):
        raise ToolboxTalkSensitiveError(
            f'{field} must not contain secret or personal data')
    key = _label_key(cleaned)
    if not key:
        raise ToolboxTalkValidationError(f'{field} is required')
    return cleaned, key


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str) or not _valid_utf8(actor):
        raise ToolboxTalkValidationError('Actor is invalid')
    cleaned = actor.strip()
    if (
        not cleaned
        or len(cleaned) > MAX_ACTOR_CHARS
        or _has_control(cleaned)
    ):
        raise ToolboxTalkValidationError('Actor is invalid')
    if _contains_sensitive(cleaned):
        return REDACTED
    return cleaned


def _clean_status(status):
    if status not in STATUSES:
        raise ToolboxTalkValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return status


def _clean_attendee_count(value):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ToolboxTalkValidationError(
            f'attendee_count must be an integer from 0 to {MAX_ATTENDEE_COUNT}')
    if value < 0 or value > MAX_ATTENDEE_COUNT:
        raise ToolboxTalkValidationError(
            f'attendee_count must be an integer from 0 to {MAX_ATTENDEE_COUNT}')
    return value


def _clean_follow_up_actions(actions):
    if actions is None:
        return []
    if not isinstance(actions, (list, tuple)):
        raise ToolboxTalkValidationError(
            'follow_up_actions must be a list of labels')
    if len(actions) > MAX_FOLLOW_UP_ACTIONS:
        raise ToolboxTalkValidationError(
            f'follow_up_actions must contain at most '
            f'{MAX_FOLLOW_UP_ACTIONS} labels')
    cleaned = []
    for item in actions:
        display, _key = _clean_label(item, 'follow_up_action_label')
        cleaned.append(display)
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise ToolboxTalkValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise ToolboxTalkValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _clean_max_talks(value):
    if type(value) is not int or not 1 <= value <= HARD_MAX_TALKS_PER_TENANT:
        raise ToolboxTalkValidationError(
            f'max_talks_per_tenant must be an integer from 1 to '
            f'{HARD_MAX_TALKS_PER_TENANT}')
    return value


def _parse_instant(value, field):
    message = f'{field} must be a timezone-aware timestamp'
    if isinstance(value, bool) or value is None:
        raise ToolboxTalkValidationError(message)
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ToolboxTalkValidationError(message)
        try:
            return value.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            raise ToolboxTalkValidationError(message) from None
    if isinstance(value, date):
        raise ToolboxTalkValidationError(message)
    if isinstance(value, (int, float)):
        try:
            numeric = float(value)
        except (TypeError, ValueError, OverflowError):
            raise ToolboxTalkValidationError(message) from None
        if not math.isfinite(numeric):
            raise ToolboxTalkValidationError(message)
        try:
            return datetime.fromtimestamp(numeric, tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise ToolboxTalkValidationError(message) from None
    if isinstance(value, str):
        if not _valid_utf8(value) or _has_control(value):
            raise ToolboxTalkValidationError(message)
        cleaned = value.strip()
        if not cleaned or len(cleaned) > 64:
            raise ToolboxTalkValidationError(message)
        try:
            if 'T' not in cleaned and 't' not in cleaned:
                raise ValueError
            parsed = datetime.fromisoformat(
                cleaned.replace('Z', '+00:00').replace('z', '+00:00'))
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError
            return parsed.astimezone(timezone.utc)
        except (ValueError, TypeError, OverflowError):
            raise ToolboxTalkValidationError(message) from None
    raise ToolboxTalkValidationError(message)


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
        allow_nan=False)


class PilotToolboxTalkRegistry:
    """Tenant-scoped opaque-label toolbox talk records and audit history."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_talks_per_tenant=DEFAULT_MAX_TALKS_PER_TENANT):
        if now is not None and not callable(now):
            raise ToolboxTalkValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise ToolboxTalkValidationError('id_generator must be callable')
        self._max_talks_per_tenant = _clean_max_talks(max_talks_per_tenant)
        self._memory = str(path) == ':memory:'
        self._path = None if self._memory else Path(path)
        self._clock = time.time if now is None else now
        self._id_generator = id_generator
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            if not self._memory:
                if (
                    not str(path)
                    or self._path.is_symlink()
                    or (self._path.exists() and self._path.is_dir())
                ):
                    raise ValueError
                prepare_private_sqlite(self._path)
                os.chmod(self._path, 0o600)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self._path),
                timeout=5,
                check_same_thread=False,
            )
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            self._db.executescript(_SCHEMA)
            self._db.commit()
        except (OSError, ValueError, sqlite3.Error):
            try:
                if self._db is not None:
                    self._db.close()
            except sqlite3.Error:
                pass
            raise ToolboxTalkStorageError(
                'Toolbox talk registry storage unavailable') from None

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
            try:
                if self._db is not None:
                    self._db.close()
            except sqlite3.Error:
                pass

    def _require_open(self):
        if self._closed or self._db is None:
            raise ToolboxTalkStorageError(
                'Toolbox talk registry storage unavailable')

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    def _resolve_at(self, at):
        if at is None:
            try:
                value = self._clock()
            except Exception:
                raise ToolboxTalkValidationError(
                    'Toolbox talk clock is invalid') from None
        else:
            value = at
        return _parse_instant(value, 'Toolbox talk timestamp')

    def _new_talk_id(self):
        if self._id_generator is None:
            return TALK_ID_PREFIX + secrets.token_hex(12)
        try:
            value = self._id_generator(TALK_ID_PREFIX)
        except Exception:
            raise ToolboxTalkValidationError(
                'Toolbox talk id generator is invalid') from None
        if not isinstance(value, str) or _TALK_ID_RE.fullmatch(value) is None:
            raise ToolboxTalkValidationError(
                'Toolbox talk id generator is invalid')
        return value

    def _fetch_locked(self, tenant_id, talk_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {TALKS_TABLE}'
                ' WHERE tenant_id=? AND talk_id=?',
                (tenant_id, talk_id),
            ).fetchone()
        except sqlite3.Error:
            raise ToolboxTalkStorageError(
                'Toolbox talk registry storage unavailable') from None

    def _append_event_locked(self, tenant_id, talk_id, action, actor,
                             at_iso, detail):
        payload = _canonical_json(detail)
        try:
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id,talk_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, talk_id, action, actor, at_iso, payload),
            )
        except sqlite3.Error:
            raise ToolboxTalkStorageError(
                'Toolbox talk registry storage unavailable') from None

    @staticmethod
    def _public_talk(row):
        try:
            actions = json.loads(row['follow_up_actions'])
        except (TypeError, ValueError, json.JSONDecodeError):
            raise ToolboxTalkStorageError(
                'Toolbox talk registry storage unavailable') from None
        if not isinstance(actions, list):
            raise ToolboxTalkStorageError(
                'Toolbox talk registry storage unavailable')
        status = row['status']
        return {
            'talk_id': row['talk_id'],
            'tenant_id': row['tenant_id'],
            'site_label': row['site_label'],
            'topic_label': row['topic_label'],
            'presenter_role_label': row['presenter_role_label'],
            'scheduled_for': row['scheduled_for'],
            'attendee_count': int(row['attendee_count']),
            'follow_up_actions': actions,
            'follow_up_action_count': len(actions),
            'status': status,
            'is_scheduled': status == 'scheduled',
            'is_held': status == 'held',
            'is_cancelled': status == 'cancelled',
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'updated_by': row['updated_by'],
            'updated_at': row['updated_at'],
            'status_changed_by': row['status_changed_by'],
            'status_changed_at': row['status_changed_at'],
            'held_by': row['held_by'],
            'held_at': row['held_at'],
            'cancelled_by': row['cancelled_by'],
            'cancelled_at': row['cancelled_at'],
            'revision': int(row['revision']),
            'record_source': RECORD_SOURCE,
            'labels_only': True,
            'personal_data_stored': False,
            'attendance_verified': False,
            'legal_safety_compliance_claimed': False,
            'label_only_notice': LABEL_ONLY_NOTICE,
            'external_calls': 0,
        }

    @staticmethod
    def _event_public(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError, json.JSONDecodeError):
            raise ToolboxTalkStorageError(
                'Toolbox talk registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise ToolboxTalkStorageError(
                'Toolbox talk registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'talk_id': row['talk_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def schedule_talk(self, tenant_id, *, site_label, topic_label,
                      presenter_role_label, scheduled_for, attendee_count,
                      follow_up_actions=None, actor=None, at=None,
                      talk_id=None, **extra):
        """Create one immutable own-tenant scheduled toolbox talk."""
        if extra:
            raise ToolboxTalkValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        site_display, site_key = _clean_label(site_label, 'site_label')
        topic_display, topic_key = _clean_label(topic_label, 'topic_label')
        role_display, role_key = _clean_label(
            presenter_role_label, 'presenter_role_label')
        scheduled_dt = _parse_instant(scheduled_for, 'scheduled_for')
        scheduled_iso = _iso(scheduled_dt)
        attendee_count = _clean_attendee_count(attendee_count)
        follow_ups = _clean_follow_up_actions(follow_up_actions)
        follow_ups_json = _canonical_json(follow_ups)
        actor = _clean_actor(actor)
        created_dt = self._resolve_at(at)
        created_iso = _iso(created_dt)
        explicit_id = None
        if talk_id is not None:
            explicit_id = _clean_talk_id(talk_id)
        detail = {
            'site_label': site_display,
            'topic_label': topic_display,
            'presenter_role_label': role_display,
            'scheduled_for': scheduled_iso,
            'attendee_count': attendee_count,
            'follow_up_actions': follow_ups,
            'status': 'scheduled',
            'revision': 1,
            'record_source': RECORD_SOURCE,
            'labels_only': True,
            'personal_data_stored': False,
            'attendance_verified': False,
            'legal_safety_compliance_claimed': False,
            'external_calls': 0,
        }
        attempts = 1 if explicit_id is not None else ID_ALLOCATION_ATTEMPTS
        with self._lock:
            self._require_open()
            for _attempt in range(attempts):
                candidate_id = (
                    explicit_id if explicit_id is not None
                    else self._new_talk_id())
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    existing = self._db.execute(
                        f'SELECT 1 FROM {TALKS_TABLE}'
                        ' WHERE tenant_id=? AND talk_id=?',
                        (tenant_id, candidate_id),
                    ).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        if explicit_id is not None:
                            raise ToolboxTalkConflictError(
                                'Toolbox talk already exists')
                        continue
                    count_row = self._db.execute(
                        f'SELECT COUNT(*) FROM {TALKS_TABLE}'
                        ' WHERE tenant_id=?',
                        (tenant_id,),
                    ).fetchone()
                    if int(count_row[0]) >= self._max_talks_per_tenant:
                        self._rollback_quietly()
                        raise ToolboxTalkLimitError(
                            'Toolbox talk limit reached')
                    self._db.execute(
                        f'INSERT INTO {TALKS_TABLE}'
                        '(tenant_id,talk_id,site_label,site_key,topic_label,'
                        ' topic_key,presenter_role_label,presenter_role_key,'
                        ' scheduled_for,attendee_count,follow_up_actions,'
                        ' status,revision,created_by,created_at,updated_by,'
                        ' updated_at,status_changed_by,status_changed_at,'
                        ' held_by,held_at,cancelled_by,cancelled_at)'
                        ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        (
                            tenant_id, candidate_id, site_display, site_key,
                            topic_display, topic_key, role_display, role_key,
                            scheduled_iso, attendee_count, follow_ups_json,
                            'scheduled', 1, actor, created_iso, actor,
                            created_iso, actor, created_iso, None, None, None,
                            None,
                        ),
                    )
                    row = self._fetch_locked(tenant_id, candidate_id)
                    if row is None:
                        raise ToolboxTalkStorageError(
                            'Toolbox talk registry storage unavailable')
                    snapshot = self._public_talk(row)
                    self._append_event_locked(
                        tenant_id, candidate_id, 'created', actor, created_iso,
                        detail)
                    self._db.commit()
                except ToolboxTalkError:
                    self._rollback_quietly()
                    raise
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise ToolboxTalkStorageError(
                        'Toolbox talk registry storage unavailable') from None
                return snapshot
        raise ToolboxTalkStorageError('Could not allocate toolbox talk id')

    create_talk = schedule_talk

    def get_talk(self, tenant_id, talk_id):
        """Return one own-tenant public toolbox talk or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        talk_id = _clean_talk_id(talk_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(tenant_id, talk_id)
        return self._public_talk(row) if row is not None else None

    def update_status(self, tenant_id, talk_id, status, *, actor=None, at=None,
                      **extra):
        """Apply one legal own-tenant scheduled->held/cancelled transition."""
        if extra:
            raise ToolboxTalkValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        talk_id = _clean_talk_id(talk_id)
        status = _clean_status(status)
        actor = _clean_actor(actor)
        transition_dt = self._resolve_at(at)
        transition_iso = _iso(transition_dt)
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(tenant_id, talk_id)
                if row is None:
                    self._rollback_quietly()
                    raise ToolboxTalkNotFoundError('Toolbox talk not found')
                current = row['status']
                if status not in LEGAL_TRANSITIONS.get(current, ()):
                    self._rollback_quietly()
                    raise ToolboxTalkStateError(
                        'Invalid toolbox talk status transition')
                previous_update = _parse_instant(
                    row['updated_at'], 'Toolbox talk update time')
                if transition_dt < previous_update:
                    self._rollback_quietly()
                    raise ToolboxTalkStateError(
                        'Toolbox talk update time cannot precede the previous update')
                new_revision = int(row['revision']) + 1
                if status == 'held':
                    self._db.execute(
                        f'UPDATE {TALKS_TABLE} SET status=?, revision=?,'
                        ' updated_by=?, updated_at=?, status_changed_by=?,'
                        ' status_changed_at=?, held_by=?, held_at=?,'
                        ' cancelled_by=NULL, cancelled_at=NULL'
                        ' WHERE tenant_id=? AND talk_id=?',
                        (
                            status, new_revision, actor, transition_iso, actor,
                            transition_iso, actor, transition_iso, tenant_id,
                            talk_id,
                        ),
                    )
                else:
                    self._db.execute(
                        f'UPDATE {TALKS_TABLE} SET status=?, revision=?,'
                        ' updated_by=?, updated_at=?, status_changed_by=?,'
                        ' status_changed_at=?, held_by=NULL, held_at=NULL,'
                        ' cancelled_by=?, cancelled_at=?'
                        ' WHERE tenant_id=? AND talk_id=?',
                        (
                            status, new_revision, actor, transition_iso, actor,
                            transition_iso, actor, transition_iso, tenant_id,
                            talk_id,
                        ),
                    )
                row = self._fetch_locked(tenant_id, talk_id)
                if row is None:
                    raise ToolboxTalkStorageError(
                        'Toolbox talk registry storage unavailable')
                snapshot = self._public_talk(row)
                self._append_event_locked(
                    tenant_id, talk_id, 'status_changed', actor, transition_iso,
                    {
                        'from_status': current,
                        'to_status': status,
                        'revision': new_revision,
                    },
                )
                self._db.commit()
            except ToolboxTalkError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise ToolboxTalkStorageError(
                    'Toolbox talk registry storage unavailable') from None
            return snapshot

    def mark_held(self, tenant_id, talk_id, *, actor=None, at=None):
        return self.update_status(
            tenant_id, talk_id, 'held', actor=actor, at=at)

    hold_talk = mark_held
    record_held = mark_held

    def cancel_talk(self, tenant_id, talk_id, *, actor=None, at=None):
        return self.update_status(
            tenant_id, talk_id, 'cancelled', actor=actor, at=at)

    mark_cancelled = cancel_talk

    def list_talks(self, tenant_id, *, status=None, site_label=None,
                   topic_label=None, presenter_role_label=None,
                   limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant talks chronologically with strict filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status(status)
        site_key = None
        if site_label is not None:
            _display, site_key = _clean_label(site_label, 'site_label')
        topic_key = None
        if topic_label is not None:
            _display, topic_key = _clean_label(topic_label, 'topic_label')
        role_key = None
        if presenter_role_label is not None:
            _display, role_key = _clean_label(
                presenter_role_label, 'presenter_role_label')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if site_key is not None:
            clauses.append('site_key=?')
            params.append(site_key)
        if topic_key is not None:
            clauses.append('topic_key=?')
            params.append(topic_key)
        if role_key is not None:
            clauses.append('presenter_role_key=?')
            params.append(role_key)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {TALKS_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY scheduled_for ASC, talk_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise ToolboxTalkStorageError(
                    'Toolbox talk registry storage unavailable') from None
        items = [self._public_talk(row) for row in rows]
        return {'items': items, 'count': len(items)}

    def status_summary(self, tenant_id):
        """Return deterministic own-tenant lifecycle counts."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f'SELECT status, COUNT(*) FROM {TALKS_TABLE}'
                    ' WHERE tenant_id=? GROUP BY status',
                    (tenant_id,),
                ).fetchall()
            except sqlite3.Error:
                raise ToolboxTalkStorageError(
                    'Toolbox talk registry storage unavailable') from None
        counts = {name: 0 for name in STATUSES}
        for row in rows:
            if row[0] in counts:
                counts[row[0]] = int(row[1])
        return {
            'tenant_id': tenant_id,
            'total': sum(counts.values()),
            'scheduled': counts['scheduled'],
            'held': counts['held'],
            'cancelled': counts['cancelled'],
        }

    def list_events(self, tenant_id, *, talk_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return chronological own-tenant append-only toolbox-talk audit."""
        tenant_id = _clean_tenant_id(tenant_id)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if talk_id is not None:
            clauses.append('talk_id=?')
            params.append(_clean_talk_id(talk_id))
        if action is not None:
            if action not in EVENT_ACTIONS:
                raise ToolboxTalkValidationError(
                    'action must be one of: ' + ', '.join(EVENT_ACTIONS))
            clauses.append('action=?')
            params.append(action)
        limit, offset = _clean_limit_offset(limit, offset)
        params.extend([limit, offset])
        query = (
            f'SELECT * FROM {EVENTS_TABLE} WHERE ' + ' AND '.join(clauses)
            + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise ToolboxTalkStorageError(
                    'Toolbox talk registry storage unavailable') from None
        return [self._event_public(row) for row in rows]

    list_history = list_events
    list_audit = list_events


PilotToolboxTalkStore = PilotToolboxTalkRegistry
ToolboxTalkRegistry = PilotToolboxTalkRegistry
ToolboxTalkStore = PilotToolboxTalkRegistry

__all__ = [
    'TALKS_TABLE',
    'EVENTS_TABLE',
    'TALK_ID_PREFIX',
    'TALK_ID_PATTERN',
    'STATUSES',
    'LEGAL_TRANSITIONS',
    'EVENT_ACTIONS',
    'RECORD_SOURCE',
    'LABEL_ONLY_NOTICE',
    'DEFAULT_MAX_TALKS_PER_TENANT',
    'HARD_MAX_TALKS_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_TALK_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_ACTOR_CHARS',
    'MAX_ATTENDEE_COUNT',
    'MAX_FOLLOW_UP_ACTIONS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'ToolboxTalkError',
    'ToolboxTalkValidationError',
    'ToolboxTalkSensitiveError',
    'ToolboxTalkNotFoundError',
    'ToolboxTalkConflictError',
    'ToolboxTalkStateError',
    'ToolboxTalkLimitError',
    'ToolboxTalkStorageError',
    'PilotToolboxTalkRegistry',
    'PilotToolboxTalkStore',
    'ToolboxTalkRegistry',
    'ToolboxTalkStore',
]

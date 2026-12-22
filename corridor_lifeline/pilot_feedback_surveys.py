"""Tenant-scoped pilot feedback survey registry backend (A459, stdlib only).

Audit of existing pilot modules before adding this module (2026-12-22):
- ``feedback_loop.py`` (A290) stores tenant-scoped customer feedback items
  with category/title/message free text, workflow states new/triaged/actioned/
  closed and counts; it is not a survey label/lifecycle registry, has no
  bounded numeric response score model, no draft/open/closed survey lifecycle,
  no response distribution/mean rollups and its message/title free-text/PII
  fields are intentionally NOT reused here.
- ``pilot_consent_registry.py`` (A335), ``pilot_release_registry.py`` (A456),
  ``pilot_emergency_drills.py`` (A417), ``pilot_notification_prefs.py`` and
  other recent tenant registries share established private-SQLite 0600/0700
  patterns, bounded secret/PII-free labels, injected aware UTC clocks,
  lifecycle triggers, append-only audit events, deterministic list/filter/
  pagination and rollups, and fixed secret-free errors. Repo-wide grep found
  no feedback survey registry capability and suggested NEW paths
  ``corridor_lifeline/pilot_feedback_surveys.py`` and
  ``tests/test_pilot_feedback_surveys.py`` were absent. A459 adds ONE new
  standalone module + NEW synthetic tests; no ``mining_server.py``, OpenAPI,
  CLI, sibling module/file/row or frontend/UI/styles/templates is edited.

Honesty and privacy boundary (labels/synthetic scores only; no real
respondents or customers claimed):
Every survey label, bounded response score, actor and timestamp is caller-
supplied synthetic input. This module stores opaque label and score metadata
only; there are no respondent/person/customer/contact/email/phone/address/
free-text-note/secret/price/licence columns and no link to any real person.
Responses are anonymous bounded integers; public responses/events never store
or echo respondent identity. No survey is sent, no respondent is contacted,
no real customer/respondent data is claimed and no external/network/email/
provider/deployment call occurs. Every public survey/response/rollup carries
``synthetic_only=True``, ``real_respondents_claimed=False`` and
``external_calls=0``; survey records also carry ``real_customer_data=False``,
``pii_collected=False`` and ``record_source='caller_supplied_synthetic'``.
Synthetic local SQLite fixtures only. **NOT YET READY FOR PILOTS** retained.

Public contract:
- Constants: ``SURVEYS_TABLE='pilot_feedback_surveys'``,
  ``RESPONSES_TABLE='pilot_feedback_survey_responses'``,
  ``EVENTS_TABLE='pilot_feedback_survey_events'``,
  ``SURVEY_ID_PREFIX='srv_'``, ``SURVEY_ID_PATTERN=r'^srv_[0-9a-f]{24}$'``,
  ``RESPONSE_ID_PREFIX='rsp_'``, ``RESPONSE_ID_PATTERN=r'^rsp_[0-9a-f]{24}$'``,
  ``STATUSES=('draft','open','closed')``,
  ``LEGAL_TRANSITIONS={'draft':('open',),'open':('closed',),'closed':()}``,
  ``EVENT_ACTIONS=('created','opened','closed','response_recorded')``,
  ``MIN_SCORE=1``, ``MAX_SCORE=5``,
  ``RECORD_SOURCE='caller_supplied_synthetic'``,
  ``DEFAULT_MAX_SURVEYS_PER_TENANT=5000`` /
  ``HARD_MAX_SURVEYS_PER_TENANT=20000``,
  ``DEFAULT_MAX_RESPONSES_PER_SURVEY=5000`` /
  ``HARD_MAX_RESPONSES_PER_SURVEY=20000``, label/actor/list bounds,
  ``LABEL_ONLY_NOTICE=...`` and ``REDACTED='[REDACTED]'``.
- ``PilotFeedbackSurveyRegistry(path, *, now=None, id_generator=None,
  max_surveys_per_tenant=5000, max_responses_per_survey=5000)`` (aliases
  ``FeedbackSurveyRegistry``, ``PilotFeedbackSurveyStore``,
  ``FeedbackSurveyStore``) stores own-tenant surveys, anonymous responses and
  append-only events in private SQLite tables ``pilot_feedback_surveys``,
  ``pilot_feedback_survey_responses`` and ``pilot_feedback_survey_events`` via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse work). Future wiring
  should pass the existing private ``pilot.sqlite3`` path so existing backup/
  restore snapshots cover all three tables without another DB file. SQLite
  triggers reject DELETE and every survey UPDATE except legal status
  transitions preserving immutable identity/label/created fields with revision
  +1 and nondecreasing updated/status-change timestamps; response/event rows
  reject UPDATE/DELETE; responses can only be inserted while the own-tenant
  survey is ``open``.
- ``create_survey(tenant_id, *, survey_label, actor=None, at=None,
  survey_id=None, **extra)`` validates clean trimmed UTF-8/control-free
  secret/PII-free bounded survey label (max 160; email/phone/URL/secret
  rejected), bounded actor (default ``system``; secret/PII/URL actor stored
  ``[REDACTED]``), injected clock/explicit aware ``at`` and optional explicit
  ``srv_<24hex>`` id. Extra fields are rejected ``Unsupported fields are not
  accepted``. Generates ``srv_``+24 lowercase hex ids via optional injectable
  ``id_generator(prefix)`` with bounded collision retry; duplicate own-tenant
  survey id raises ``FeedbackSurveyConflictError`` no mutation; same labels/
  ids allowed across tenants; per-tenant survey cap enforced transactionally.
  Atomically creates one ``draft`` survey (revision 1) plus ``created`` event.
  Public survey keys: ``survey_id``, ``tenant_id``, ``survey_label``,
  ``status``, ``is_draft``, ``is_open``, ``is_closed``, ``response_count``,
  ``created_at``, ``created_by``, ``updated_at``, ``updated_by``,
  ``status_changed_at``, ``opened_at``, ``opened_by``, ``closed_at``,
  ``closed_by``, ``revision``, ``record_source``, ``synthetic_only=True``,
  ``real_respondents_claimed=False``, ``real_customer_data=False``,
  ``pii_collected=False`` and ``external_calls=0``.
- Lifecycle: only ``draft -> open`` (``open_survey(tenant_id, survey_id, *,
  actor=None, at=None, **extra)``) and ``open -> closed``
  (``close_survey(...)``); ``closed`` terminal. ``draft`` accepts no
  responses. Same/illegal transitions raise fixed ``FeedbackSurveyStateError(
  'Invalid survey status transition')``; backwards time raises
  ``FeedbackSurveyStateError('Survey update time cannot precede the previous
  update')``; missing/foreign targets raise generic
  ``FeedbackSurveyNotFoundError('Survey record not found')``. Transitions
  bump revision, update status/opened/closed metadata and append one
  ``opened``/``closed`` event atomically.
- Responses: ``record_response(tenant_id, survey_id, *, score, actor=None,
  at=None, response_id=None, **extra)`` requires an own-tenant ``open`` survey
  (draft/closed reject fixed ``FeedbackSurveyStateError('Survey is not open
  for responses')``), bounded integer score strictly in ``1..5`` (bool/float/
  string rejected), response time not before survey opening, optional explicit
  ``rsp_<24hex>`` id or injectable generator with collision retry, per-survey
  response cap enforced transactionally, and optional sanitized actor for the
  audit event only. Stores no respondent/PII field; public response keys are
  ``response_id``, ``tenant_id``, ``survey_id``, ``score``, ``submitted_at``,
  ``record_source``, ``synthetic_only=True``, ``real_respondent_claimed=False``
  and ``external_calls=0``. Atomically appends one immutable response +
  ``response_recorded`` event (detail response_id/score only).
- Queries/aggregates: ``get_survey(tenant_id, survey_id)`` returns own public
  survey (with response_count) or None foreign/missing.
  ``list_surveys(tenant_id, *, status=None, survey_label=None, limit=200,
  offset=0)`` returns ``{'items','count'}`` ordered ``created_at DESC,
  survey_id ASC`` with validated status/label-key filters and strict bounded
  pagination. ``list_responses(tenant_id, survey_id, *, score=None, limit=200,
  offset=0)`` returns ``{'items','count'}`` own-tenant chronological responses
  (submitted_at ASC, response_id ASC) with optional bounded score filter;
  foreign/missing survey yields empty page. ``survey_rollup(tenant_id,
  survey_id)`` (alias ``aggregate``) returns own survey aggregate or None:
  tenant_id/survey_id/survey_label/status/response_count/score_sum/
  mean_score/mean_available/distribution (keys '1'..'5' counts) and honesty
  flags; mean_score is None/``mean_available=False`` when count is zero (never
  invented). ``rollups(tenant_id)`` returns tenant_id/survey_count/
  surveys_by_status/response_count/score_sum/mean_score/mean_available/
  distribution/by_survey (sorted survey_id) and honesty flags.
  ``list_events(tenant_id, *, survey_id=None, action=None, limit=200,
  offset=0)`` (aliases ``list_history``/``list_audit``) returns chronological
  append-only own-tenant events with fixed keys event_id/tenant_id/survey_id/
  action/actor/at/detail; detail holds fixed labels/score/status/revision only.
- Strict tenant isolation and fixed secret-free validation/secret/PII/
  conflict/notfound/state/limit/storage/clock/id-generator errors with status/
  code attributes that never echo raw inputs, ids, labels, secrets or paths.
  Imports only stdlib plus existing ``tenant_auth.prepare_private_sqlite``;
  no network, email, provider, deployment or external call occurs.
  **NOT YET READY FOR PILOTS** retained.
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
import unicodedata

from .tenant_auth import prepare_private_sqlite

SURVEYS_TABLE = 'pilot_feedback_surveys'
RESPONSES_TABLE = 'pilot_feedback_survey_responses'
EVENTS_TABLE = 'pilot_feedback_survey_events'
SURVEY_ID_PREFIX = 'srv_'
SURVEY_ID_PATTERN = r'^srv_[0-9a-f]{24}$'
RESPONSE_ID_PREFIX = 'rsp_'
RESPONSE_ID_PATTERN = r'^rsp_[0-9a-f]{24}$'
STATUSES = ('draft', 'open', 'closed')
LEGAL_TRANSITIONS = {
    'draft': ('open',),
    'open': ('closed',),
    'closed': (),
}
EVENT_ACTIONS = ('created', 'opened', 'closed', 'response_recorded')
MIN_SCORE = 1
MAX_SCORE = 5
RECORD_SOURCE = 'caller_supplied_synthetic'
DEFAULT_MAX_SURVEYS_PER_TENANT = 5000
HARD_MAX_SURVEYS_PER_TENANT = 20000
DEFAULT_MAX_RESPONSES_PER_SURVEY = 5000
HARD_MAX_RESPONSES_PER_SURVEY = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
LABEL_ONLY_NOTICE = (
    'Synthetic caller-supplied survey labels and anonymous bounded scores '
    'only; no real respondents, customers, invitations, sending, PII, '
    'certification, compliance or live survey feed is claimed or performed.'
)

_SURVEY_ID_RE = re.compile(SURVEY_ID_PATTERN)
_RESPONSE_ID_RE = re.compile(RESPONSE_ID_PATTERN)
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
    r'|\+?\d(?:[\s().-]*\d){8,}'
    r'|\b\d{9,}\b)')
_URL_RE = re.compile(r'(?i)\b(?:https?|ftp)://\S+')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_feedback_surveys (
    tenant_id TEXT NOT NULL,
    survey_id TEXT NOT NULL,
    survey_label TEXT NOT NULL,
    survey_key TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('draft','open','closed')),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    opened_by TEXT,
    opened_at TEXT,
    closed_by TEXT,
    closed_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, survey_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_feedback_surveys_tenant_created
    ON pilot_feedback_surveys(tenant_id, created_at DESC, survey_id ASC);
CREATE TABLE IF NOT EXISTS pilot_feedback_survey_responses (
    tenant_id TEXT NOT NULL,
    response_id TEXT NOT NULL,
    survey_id TEXT NOT NULL,
    score INTEGER NOT NULL CHECK(score >= 1 AND score <= 5),
    submitted_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, response_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_feedback_survey_responses_survey
    ON pilot_feedback_survey_responses(tenant_id, survey_id,
                                      submitted_at ASC, response_id ASC);
CREATE TABLE IF NOT EXISTS pilot_feedback_survey_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    survey_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'created','opened','closed','response_recorded')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_feedback_survey_events_tenant
    ON pilot_feedback_survey_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_feedback_surveys_no_delete
    BEFORE DELETE ON pilot_feedback_surveys
    BEGIN SELECT RAISE(ABORT, 'pilot feedback surveys are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_feedback_surveys_lifecycle_only
    BEFORE UPDATE ON pilot_feedback_surveys
    WHEN NOT (
        NEW.tenant_id = OLD.tenant_id
        AND NEW.survey_id = OLD.survey_id
        AND NEW.survey_label = OLD.survey_label
        AND NEW.survey_key = OLD.survey_key
        AND NEW.created_by = OLD.created_by
        AND NEW.created_at = OLD.created_at
        AND NEW.revision = OLD.revision + 1
        AND NEW.updated_at >= OLD.updated_at
        AND NEW.status_changed_at >= OLD.status_changed_at
        AND NEW.updated_at = NEW.status_changed_at
        AND (
            (OLD.status = 'draft'
             AND NEW.status = 'open'
             AND NEW.opened_at IS NOT NULL
             AND NEW.opened_by IS NOT NULL
             AND NEW.closed_at IS NULL
             AND NEW.closed_by IS NULL)
            OR
            (OLD.status = 'open'
             AND NEW.status = 'closed'
             AND NEW.opened_at = OLD.opened_at
             AND NEW.opened_by = OLD.opened_by
             AND NEW.closed_at IS NOT NULL
             AND NEW.closed_by IS NOT NULL)
        )
    )
    BEGIN SELECT RAISE(ABORT, 'pilot feedback surveys only allow legal lifecycle transitions'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_feedback_survey_responses_no_update
    BEFORE UPDATE ON pilot_feedback_survey_responses
    BEGIN SELECT RAISE(ABORT, 'pilot feedback survey responses are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_feedback_survey_responses_no_delete
    BEFORE DELETE ON pilot_feedback_survey_responses
    BEGIN SELECT RAISE(ABORT, 'pilot feedback survey responses are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_feedback_survey_responses_open_only
    BEFORE INSERT ON pilot_feedback_survey_responses
    WHEN (SELECT status FROM pilot_feedback_surveys
          WHERE tenant_id=NEW.tenant_id AND survey_id=NEW.survey_id) != 'open'
    BEGIN SELECT RAISE(ABORT, 'pilot feedback survey is not open'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_feedback_survey_events_no_update
    BEFORE UPDATE ON pilot_feedback_survey_events
    BEGIN SELECT RAISE(ABORT, 'pilot feedback survey events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_feedback_survey_events_no_delete
    BEFORE DELETE ON pilot_feedback_survey_events
    BEGIN SELECT RAISE(ABORT, 'pilot feedback survey events are append-only'); END;
"""


class FeedbackSurveyError(ValueError):
    """Fixed, secret-free feedback survey error base."""

    status = 400
    code = 'feedback_survey_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class FeedbackSurveyValidationError(FeedbackSurveyError):
    status = 422
    code = 'feedback_survey_validation_error'


class FeedbackSurveySecretError(FeedbackSurveyValidationError):
    code = 'feedback_survey_secret_error'


class FeedbackSurveyPIIError(FeedbackSurveyValidationError):
    code = 'feedback_survey_pii_error'


class FeedbackSurveyNotFoundError(FeedbackSurveyError):
    status = 404
    code = 'feedback_survey_not_found'


class FeedbackSurveyConflictError(FeedbackSurveyError):
    status = 409
    code = 'feedback_survey_conflict'


class FeedbackSurveyStateError(FeedbackSurveyError):
    status = 409
    code = 'feedback_survey_state_error'


class FeedbackSurveyLimitError(FeedbackSurveyError):
    status = 409
    code = 'feedback_survey_limit_error'


class FeedbackSurveyStorageError(FeedbackSurveyError):
    status = 503
    code = 'feedback_survey_storage_unavailable'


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
        raise FeedbackSurveyValidationError('A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise FeedbackSurveySecretError(
            'tenant_id must not contain secret-like values')
    if _PII_TEXT.search(tenant_id) or _URL_RE.search(tenant_id):
        raise FeedbackSurveyPIIError(
            'tenant_id must not contain personal or contact-like values')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise FeedbackSurveyValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise FeedbackSurveyValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise FeedbackSurveyValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise FeedbackSurveyValidationError(
            label + ' must be at most %d characters' % max_chars)
    if _SECRET_TEXT.search(cleaned):
        raise FeedbackSurveySecretError(
            label + ' must not contain secret-like values')
    if _PII_TEXT.search(cleaned) or _URL_RE.search(cleaned):
        raise FeedbackSurveyPIIError(
            label + ' must not contain personal or contact-like values')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key:
        raise FeedbackSurveyValidationError(label + ' is invalid')
    return cleaned, key


def _clean_survey_id(value):
    if not isinstance(value, str) or _SURVEY_ID_RE.fullmatch(value) is None:
        raise FeedbackSurveyValidationError('survey_id is invalid')
    return value


def _clean_response_id(value):
    if not isinstance(value, str) or _RESPONSE_ID_RE.fullmatch(value) is None:
        raise FeedbackSurveyValidationError('response_id is invalid')
    return value


def _validate_status(value):
    if not isinstance(value, str) or value not in STATUSES:
        raise FeedbackSurveyValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return value


def _validate_action(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise FeedbackSurveyValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_score(value):
    if type(value) is not int or not MIN_SCORE <= value <= MAX_SCORE:
        raise FeedbackSurveyValidationError(
            'score must be an integer from %d to %d' % (MIN_SCORE, MAX_SCORE))
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise FeedbackSurveyValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise FeedbackSurveyValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise FeedbackSurveyValidationError('actor is invalid')
    if _contains_sensitive(cleaned):
        return REDACTED
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise FeedbackSurveyValidationError(
            'limit must be an integer from 1 to %d' % MAX_LIST_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise FeedbackSurveyValidationError(
            'offset must be an integer from 0 to %d' % MAX_LIST_OFFSET)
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


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


_SURVEY_SELECT = (
    'SELECT s.*,'
    ' (SELECT COUNT(*) FROM ' + RESPONSES_TABLE + ' r'
    '   WHERE r.tenant_id=s.tenant_id AND r.survey_id=s.survey_id)'
    '   AS response_count'
    ' FROM ' + SURVEYS_TABLE + ' s'
)


class PilotFeedbackSurveyRegistry:
    """Private SQLite tenant feedback survey registry and anonymous scores."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_surveys_per_tenant=DEFAULT_MAX_SURVEYS_PER_TENANT,
                 max_responses_per_survey=DEFAULT_MAX_RESPONSES_PER_SURVEY):
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise FeedbackSurveyValidationError('path is invalid') from None
        if now is not None and not callable(now):
            raise FeedbackSurveyValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise FeedbackSurveyValidationError('id_generator must be callable')
        if (type(max_surveys_per_tenant) is not int
                or not 1 <= max_surveys_per_tenant
                <= HARD_MAX_SURVEYS_PER_TENANT):
            raise FeedbackSurveyValidationError(
                'max_surveys_per_tenant must be an integer from 1 to %d'
                % HARD_MAX_SURVEYS_PER_TENANT)
        if (type(max_responses_per_survey) is not int
                or not 1 <= max_responses_per_survey
                <= HARD_MAX_RESPONSES_PER_SURVEY):
            raise FeedbackSurveyValidationError(
                'max_responses_per_survey must be an integer from 1 to %d'
                % HARD_MAX_RESPONSES_PER_SURVEY)
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_surveys_per_tenant = max_surveys_per_tenant
        self.max_responses_per_survey = max_responses_per_survey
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
            raise FeedbackSurveyStorageError(
                'Feedback survey registry storage unavailable') from None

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
            raise FeedbackSurveyStorageError(
                'Feedback survey registry storage unavailable')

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
                raise FeedbackSurveyError(
                    'Feedback survey clock is invalid') from None
            try:
                return _parse_instant(value)
            except ValueError:
                raise FeedbackSurveyError(
                    'Feedback survey clock is invalid') from None
        try:
            return _parse_instant(at)
        except ValueError:
            raise FeedbackSurveyValidationError(
                'at must be a timezone-aware timestamp') from None

    def _new_id(self, prefix, pattern):
        if self._id_generator is None:
            return prefix + secrets.token_hex(12)
        try:
            value = self._id_generator(prefix)
        except Exception:
            raise FeedbackSurveyError(
                'Feedback survey id generator is invalid') from None
        if not isinstance(value, str) or pattern.fullmatch(value) is None:
            raise FeedbackSurveyError(
                'Feedback survey id generator is invalid')
        return value

    def _new_survey_id(self):
        return self._new_id(SURVEY_ID_PREFIX, _SURVEY_ID_RE)

    def _new_response_id(self):
        return self._new_id(RESPONSE_ID_PREFIX, _RESPONSE_ID_RE)

    @staticmethod
    def _fetch_survey_locked(db, tenant_id, survey_id):
        try:
            return db.execute(
                _SURVEY_SELECT + ' WHERE s.tenant_id=? AND s.survey_id=?',
                (tenant_id, survey_id)).fetchone()
        except sqlite3.Error:
            raise FeedbackSurveyStorageError(
                'Feedback survey registry storage unavailable') from None

    @staticmethod
    def _append_event_locked(db, tenant_id, survey_id, action, actor, at,
                             detail):
        try:
            db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,survey_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, survey_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise FeedbackSurveyStorageError(
                'Feedback survey registry storage unavailable') from None

    @staticmethod
    def _public_survey(row):
        status = row['status']
        if status not in STATUSES:
            raise FeedbackSurveyStorageError(
                'Feedback survey registry storage unavailable')
        return {
            'survey_id': row['survey_id'],
            'tenant_id': row['tenant_id'],
            'survey_label': row['survey_label'],
            'status': status,
            'is_draft': status == 'draft',
            'is_open': status == 'open',
            'is_closed': status == 'closed',
            'response_count': int(row['response_count']),
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'opened_at': row['opened_at'],
            'opened_by': row['opened_by'],
            'closed_at': row['closed_at'],
            'closed_by': row['closed_by'],
            'revision': int(row['revision']),
            'record_source': RECORD_SOURCE,
            'synthetic_only': True,
            'real_respondents_claimed': False,
            'real_customer_data': False,
            'pii_collected': False,
            'external_calls': 0,
        }

    @staticmethod
    def _public_response(row):
        return {
            'response_id': row['response_id'],
            'tenant_id': row['tenant_id'],
            'survey_id': row['survey_id'],
            'score': int(row['score']),
            'submitted_at': row['submitted_at'],
            'record_source': RECORD_SOURCE,
            'synthetic_only': True,
            'real_respondent_claimed': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise FeedbackSurveyStorageError(
                'Feedback survey registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise FeedbackSurveyStorageError(
                'Feedback survey registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'survey_id': row['survey_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def create_survey(self, tenant_id, *, survey_label, actor=None, at=None,
                      survey_id=None, **extra):
        """Create one own-tenant draft survey + created event."""
        if extra:
            raise FeedbackSurveyValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        label, label_key = _clean_label(survey_label, 'survey_label')
        actor = _clean_actor(actor)
        explicit_id = survey_id is not None
        if explicit_id:
            survey_id = _clean_survey_id(survey_id)
        detail = {
            'survey_label': label,
            'status': 'draft',
            'revision': 1,
            'record_source': RECORD_SOURCE,
        }
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                candidate = (survey_id if explicit_id
                             else self._new_survey_id())
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    count_row = self._db.execute(
                        'SELECT COUNT(*) FROM ' + SURVEYS_TABLE +
                        ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                    if int(count_row[0]) + 1 > self.max_surveys_per_tenant:
                        raise FeedbackSurveyLimitError(
                            'Survey record limit reached for this tenant')
                    existing = self._fetch_survey_locked(
                        self._db, tenant_id, candidate)
                    if existing is not None:
                        self._db.rollback()
                        if explicit_id:
                            raise FeedbackSurveyConflictError(
                                'Survey record already exists')
                        continue
                    self._db.execute(
                        'INSERT INTO ' + SURVEYS_TABLE +
                        '(tenant_id,survey_id,survey_label,survey_key,status,'
                        'created_by,created_at,updated_by,updated_at,'
                        'status_changed_at,opened_by,opened_at,closed_by,'
                        'closed_at,revision)'
                        " VALUES(?,?,?,?,'draft',?,?,?,?,?,NULL,NULL,NULL,NULL,1)",
                        (tenant_id, candidate, label, label_key, actor,
                         stamp, actor, stamp, stamp))
                    self._append_event_locked(
                        self._db, tenant_id, candidate, 'created', actor,
                        stamp, detail)
                    row = self._fetch_survey_locked(
                        self._db, tenant_id, candidate)
                    self._db.commit()
                    if row is None:
                        raise FeedbackSurveyStorageError(
                            'Feedback survey registry storage unavailable')
                    return self._public_survey(row)
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    if explicit_id:
                        raise FeedbackSurveyConflictError(
                            'Survey record already exists') from None
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise FeedbackSurveyStorageError(
                        'Feedback survey registry storage unavailable') from None
                except FeedbackSurveyError:
                    self._rollback_quietly()
                    raise
            raise FeedbackSurveyStorageError('Could not allocate survey id')

    def get_survey(self, tenant_id, survey_id):
        """Return one own-tenant public survey or None foreign/missing."""
        tenant_id = _clean_tenant_id(tenant_id)
        survey_id = _clean_survey_id(survey_id)
        with self._lock:
            self._require_open()
            row = self._fetch_survey_locked(self._db, tenant_id, survey_id)
            return None if row is None else self._public_survey(row)

    def _transition_survey(self, tenant_id, survey_id, new_status, actor, at,
                           extra):
        if extra:
            raise FeedbackSurveyValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        survey_id = _clean_survey_id(survey_id)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_survey_locked(
                    self._db, tenant_id, survey_id)
                if row is None:
                    raise FeedbackSurveyNotFoundError('Survey record not found')
                old_status = row['status']
                if new_status not in LEGAL_TRANSITIONS.get(old_status, ()):
                    raise FeedbackSurveyStateError(
                        'Invalid survey status transition')
                if stamp < row['updated_at'] or stamp < row['status_changed_at']:
                    raise FeedbackSurveyStateError(
                        'Survey update time cannot precede the previous update')
                revision = int(row['revision']) + 1
                if new_status == 'open':
                    cursor = self._db.execute(
                        'UPDATE ' + SURVEYS_TABLE + ' SET status=?, revision=?,'
                        ' updated_at=?, updated_by=?, status_changed_at=?,'
                        ' opened_at=?, opened_by=?'
                        ' WHERE tenant_id=? AND survey_id=? AND status=?'
                        ' AND revision=?',
                        (new_status, revision, stamp, actor, stamp, stamp,
                         actor, tenant_id, survey_id, old_status,
                         int(row['revision'])))
                    action = 'opened'
                else:
                    cursor = self._db.execute(
                        'UPDATE ' + SURVEYS_TABLE + ' SET status=?, revision=?,'
                        ' updated_at=?, updated_by=?, status_changed_at=?,'
                        ' closed_at=?, closed_by=?'
                        ' WHERE tenant_id=? AND survey_id=? AND status=?'
                        ' AND revision=?',
                        (new_status, revision, stamp, actor, stamp, stamp,
                         actor, tenant_id, survey_id, old_status,
                         int(row['revision'])))
                    action = 'closed'
                if cursor.rowcount != 1:
                    raise FeedbackSurveyStorageError(
                        'Feedback survey registry storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, survey_id, action, actor, stamp,
                    {'from_status': old_status, 'to_status': new_status,
                     'revision': revision})
                updated = self._fetch_survey_locked(
                    self._db, tenant_id, survey_id)
                self._db.commit()
                if updated is None:
                    raise FeedbackSurveyStorageError(
                        'Feedback survey registry storage unavailable')
                return self._public_survey(updated)
            except sqlite3.Error:
                self._rollback_quietly()
                raise FeedbackSurveyStorageError(
                    'Feedback survey registry storage unavailable') from None
            except FeedbackSurveyError:
                self._rollback_quietly()
                raise

    def open_survey(self, tenant_id, survey_id, *, actor=None, at=None,
                    **extra):
        """Transition draft -> open and append opened event."""
        return self._transition_survey(
            tenant_id, survey_id, 'open', actor, at, extra)

    def close_survey(self, tenant_id, survey_id, *, actor=None, at=None,
                     **extra):
        """Transition open -> closed and append closed event."""
        return self._transition_survey(
            tenant_id, survey_id, 'closed', actor, at, extra)

    def record_response(self, tenant_id, survey_id, *, score, actor=None,
                        at=None, response_id=None, **extra):
        """Append one anonymous bounded score to an own-tenant open survey."""
        if extra:
            raise FeedbackSurveyValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        survey_id = _clean_survey_id(survey_id)
        score = _clean_score(score)
        actor = _clean_actor(actor)
        explicit_id = response_id is not None
        if explicit_id:
            response_id = _clean_response_id(response_id)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                candidate = (response_id if explicit_id
                             else self._new_response_id())
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    survey = self._fetch_survey_locked(
                        self._db, tenant_id, survey_id)
                    if survey is None:
                        raise FeedbackSurveyNotFoundError(
                            'Survey record not found')
                    if survey['status'] != 'open':
                        raise FeedbackSurveyStateError(
                            'Survey is not open for responses')
                    if stamp < survey['opened_at']:
                        raise FeedbackSurveyStateError(
                            'Response time cannot precede survey opening')
                    count_row = self._db.execute(
                        'SELECT COUNT(*) FROM ' + RESPONSES_TABLE +
                        ' WHERE tenant_id=? AND survey_id=?',
                        (tenant_id, survey_id)).fetchone()
                    if int(count_row[0]) + 1 > self.max_responses_per_survey:
                        raise FeedbackSurveyLimitError(
                            'Survey response limit reached')
                    existing = self._db.execute(
                        'SELECT 1 FROM ' + RESPONSES_TABLE +
                        ' WHERE tenant_id=? AND response_id=?',
                        (tenant_id, candidate)).fetchone()
                    if existing is not None:
                        self._db.rollback()
                        if explicit_id:
                            raise FeedbackSurveyConflictError(
                                'Survey response already exists')
                        continue
                    self._db.execute(
                        'INSERT INTO ' + RESPONSES_TABLE +
                        '(tenant_id,response_id,survey_id,score,submitted_at)'
                        ' VALUES(?,?,?,?,?)',
                        (tenant_id, candidate, survey_id, score, stamp))
                    self._append_event_locked(
                        self._db, tenant_id, survey_id, 'response_recorded',
                        actor, stamp, {'response_id': candidate,
                                       'score': score})
                    row = self._db.execute(
                        'SELECT tenant_id,response_id,survey_id,score,'
                        ' submitted_at FROM ' + RESPONSES_TABLE +
                        ' WHERE tenant_id=? AND response_id=?',
                        (tenant_id, candidate)).fetchone()
                    self._db.commit()
                    if row is None:
                        raise FeedbackSurveyStorageError(
                            'Feedback survey registry storage unavailable')
                    return self._public_response(row)
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    if explicit_id:
                        raise FeedbackSurveyConflictError(
                            'Survey response already exists') from None
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise FeedbackSurveyStorageError(
                        'Feedback survey registry storage unavailable') from None
                except FeedbackSurveyError:
                    self._rollback_quietly()
                    raise
            raise FeedbackSurveyStorageError('Could not allocate response id')

    def list_surveys(self, tenant_id, *, status=None, survey_label=None,
                     limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant surveys newest-created first with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _validate_status(status)
        label_key = None
        if survey_label is not None:
            label_key = _clean_label(survey_label, 'survey_label')[1]
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['s.tenant_id=?']
        params = [tenant_id]
        for column, value in (('status', status), ('survey_key', label_key)):
            if value is not None:
                clauses.append('s.' + column + '=?')
                params.append(value)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    _SURVEY_SELECT + ' WHERE ' + ' AND '.join(clauses)
                    + ' ORDER BY s.created_at DESC, s.survey_id ASC'
                    ' LIMIT ? OFFSET ?', params + [limit, offset]).fetchall()
            except sqlite3.Error:
                raise FeedbackSurveyStorageError(
                    'Feedback survey registry storage unavailable') from None
            cards = [self._public_survey(row) for row in rows]
            return {'items': cards, 'count': len(cards)}

    def list_responses(self, tenant_id, survey_id, *, score=None,
                       limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant responses chronological with optional score filter."""
        tenant_id = _clean_tenant_id(tenant_id)
        survey_id = _clean_survey_id(survey_id)
        if score is not None:
            score = _clean_score(score)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?', 'survey_id=?']
        params = [tenant_id, survey_id]
        if score is not None:
            clauses.append('score=?')
            params.append(score)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT tenant_id,response_id,survey_id,score,submitted_at'
                    ' FROM ' + RESPONSES_TABLE + ' WHERE ' + ' AND '.join(clauses)
                    + ' ORDER BY submitted_at ASC, response_id ASC'
                    ' LIMIT ? OFFSET ?', params + [limit, offset]).fetchall()
            except sqlite3.Error:
                raise FeedbackSurveyStorageError(
                    'Feedback survey registry storage unavailable') from None
            items = [self._public_response(row) for row in rows]
            return {'items': items, 'count': len(items)}

    @staticmethod
    def _distribution_from_rows(rows):
        distribution = {str(score): 0 for score in
                        range(MIN_SCORE, MAX_SCORE + 1)}
        total = 0
        score_sum = 0
        for row in rows:
            score = int(row['score'])
            total += 1
            score_sum += score
            distribution[str(score)] += 1
        mean_available = total > 0
        mean_score = round(score_sum / total, 6) if mean_available else None
        return total, score_sum, mean_score, mean_available, distribution

    def survey_rollup(self, tenant_id, survey_id):
        """Deterministic own-survey count/mean/distribution or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        survey_id = _clean_survey_id(survey_id)
        with self._lock:
            self._require_open()
            survey = self._fetch_survey_locked(
                self._db, tenant_id, survey_id)
            if survey is None:
                return None
            try:
                rows = self._db.execute(
                    'SELECT score FROM ' + RESPONSES_TABLE +
                    ' WHERE tenant_id=? AND survey_id=?',
                    (tenant_id, survey_id)).fetchall()
            except sqlite3.Error:
                raise FeedbackSurveyStorageError(
                    'Feedback survey registry storage unavailable') from None
            total, score_sum, mean_score, mean_available, distribution = (
                self._distribution_from_rows(rows))
            return {
                'tenant_id': tenant_id,
                'survey_id': survey_id,
                'survey_label': survey['survey_label'],
                'status': survey['status'],
                'response_count': total,
                'score_sum': score_sum,
                'mean_score': mean_score,
                'mean_available': mean_available,
                'distribution': distribution,
                'synthetic_only': True,
                'real_respondents_claimed': False,
                'external_calls': 0,
            }

    aggregate = survey_rollup

    def rollups(self, tenant_id):
        """Deterministic tenant-wide survey/response aggregate rollup."""
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            try:
                surveys = self._db.execute(
                    'SELECT survey_id, survey_label, status FROM ' + SURVEYS_TABLE
                    + ' WHERE tenant_id=? ORDER BY survey_id ASC',
                    (tenant_id,)).fetchall()
                score_rows = self._db.execute(
                    'SELECT score FROM ' + RESPONSES_TABLE +
                    ' WHERE tenant_id=?', (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise FeedbackSurveyStorageError(
                    'Feedback survey registry storage unavailable') from None
            by_status = {status: 0 for status in STATUSES}
            by_survey = []
            for survey in surveys:
                status = survey['status']
                if status not in by_status:
                    raise FeedbackSurveyStorageError(
                        'Feedback survey registry storage unavailable')
                by_status[status] += 1
                rows = self._db.execute(
                    'SELECT score FROM ' + RESPONSES_TABLE +
                    ' WHERE tenant_id=? AND survey_id=?',
                    (tenant_id, survey['survey_id'])).fetchall()
                total, score_sum, mean_score, mean_available, distribution = (
                    self._distribution_from_rows(rows))
                by_survey.append({
                    'survey_id': survey['survey_id'],
                    'survey_label': survey['survey_label'],
                    'status': status,
                    'response_count': total,
                    'score_sum': score_sum,
                    'mean_score': mean_score,
                    'mean_available': mean_available,
                    'distribution': distribution,
                })
            total, score_sum, mean_score, mean_available, distribution = (
                self._distribution_from_rows(score_rows))
            return {
                'tenant_id': tenant_id,
                'survey_count': len(surveys),
                'surveys_by_status': by_status,
                'response_count': total,
                'score_sum': score_sum,
                'mean_score': mean_score,
                'mean_available': mean_available,
                'distribution': distribution,
                'by_survey': by_survey,
                'synthetic_only': True,
                'real_respondents_claimed': False,
                'external_calls': 0,
            }

    def list_events(self, tenant_id, *, survey_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """List chronological own-tenant append-only survey events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if survey_id is not None:
            survey_id = _clean_survey_id(survey_id)
        if action is not None:
            action = _validate_action(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if survey_id is not None:
            clauses.append('survey_id=?')
            params.append(survey_id)
        if action is not None:
            clauses.append('action=?')
            params.append(action)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + EVENTS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY event_id ASC LIMIT ? OFFSET ?',
                    params + [limit, offset]).fetchall()
            except sqlite3.Error:
                raise FeedbackSurveyStorageError(
                    'Feedback survey registry storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events
    list_audit = list_events


FeedbackSurveyRegistry = PilotFeedbackSurveyRegistry
PilotFeedbackSurveyStore = PilotFeedbackSurveyRegistry
FeedbackSurveyStore = PilotFeedbackSurveyRegistry

__all__ = [
    'DEFAULT_LIST_LIMIT',
    'DEFAULT_MAX_RESPONSES_PER_SURVEY',
    'DEFAULT_MAX_SURVEYS_PER_TENANT',
    'EVENT_ACTIONS',
    'EVENTS_TABLE',
    'FeedbackSurveyConflictError',
    'FeedbackSurveyError',
    'FeedbackSurveyLimitError',
    'FeedbackSurveyNotFoundError',
    'FeedbackSurveyPIIError',
    'FeedbackSurveyRegistry',
    'FeedbackSurveySecretError',
    'FeedbackSurveyStateError',
    'FeedbackSurveyStorageError',
    'FeedbackSurveyStore',
    'FeedbackSurveyValidationError',
    'HARD_MAX_RESPONSES_PER_SURVEY',
    'HARD_MAX_SURVEYS_PER_TENANT',
    'ID_ALLOCATION_ATTEMPTS',
    'LABEL_ONLY_NOTICE',
    'LEGAL_TRANSITIONS',
    'MAX_ACTOR_CHARS',
    'MAX_LABEL_CHARS',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'MAX_SCORE',
    'MAX_TENANT_ID_LENGTH',
    'MIN_SCORE',
    'PilotFeedbackSurveyRegistry',
    'PilotFeedbackSurveyStore',
    'RECORD_SOURCE',
    'REDACTED',
    'RESPONSES_TABLE',
    'RESPONSE_ID_PATTERN',
    'RESPONSE_ID_PREFIX',
    'STATUSES',
    'SURVEYS_TABLE',
    'SURVEY_ID_PATTERN',
    'SURVEY_ID_PREFIX',
]

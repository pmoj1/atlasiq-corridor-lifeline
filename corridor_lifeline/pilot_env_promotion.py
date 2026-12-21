"""Tenant-scoped pilot environment-promotion approval backend (A343, stdlib only).

Audit of existing code before this module (2026-12-21):
- ``pilot_config_changes.py`` (A329) provides tenant-scoped config-value change
  proposals, separation-of-duties approval, expiry, rollback and append-only
  events; it is a config-key/value/rollback workflow and knows nothing about
  named promotion environments or required promotion checklist attestations.
- ``pilot_tenant_provisioning.py`` (A296) creates a tenant plus first admin
  and records access state in ``auth.sqlite3``; it has no environment
  promotion request, checklist attestation, two-person approval or promotion
  history workflow.
- ``pilot_support_access.py`` (A324) has time-boxed support access grants, and
  ``tenant_audit.py`` / ``pilot_event_outbox.py`` are generic audit/outbox
  logs, not an environment promotion approval state machine. No existing file,
  HTTP route, CLI, deploy action or frontend code is edited by this lane.
- This new standalone private-SQLite module adds promotion requests limited to
  the fixed ordered environment allowlist ``sandbox`` -> ``staging`` ->
  ``production``. Only adjacent forward promotions
  (``sandbox``->``staging`` and ``staging``->``production``) are allowed:
  same-environment, downgrade (including out of production), skipped staging /
  direct sandbox->production bypass and unknown/alias environment names are
  rejected with fixed static errors. No deployment, cloud, provider, DNS,
  secret, spending, email or external call is performed; approval only updates
  this local request/audit ledger.

Contract summary:
- ``PilotEnvironmentPromotionStore(path, default_expiry_seconds=86400, now=None,
  id_generator=None)`` uses tables ``pilot_env_promotion_requests`` and
  append-only ``pilot_env_promotion_events`` in a private SQLite file (0600 via
  ``prepare_private_sqlite``; ``:memory:`` supported; context manager/idempotent
  close; injectable clock + explicit ``now`` overrides). Request ids are
  generated ``prm_<24 lowercase hex>`` by default or via an injectable
  ``id_generator(prefix)``; requests are unique per tenant and the same id may
  be used independently by another tenant.
- ``submit_request(tenant_id, *, source_environment, target_environment,
  checklist, requested_by, expires_in_seconds=None, now=None)`` requires a
  clean authenticated tenant id, one allowed adjacent forward environment
  transition, a checklist mapping containing **exactly** every required
  attestation in ``REQUIRED_CHECKLIST`` with strict boolean ``True`` (unknown
  or missing/false/non-boolean entries rejected with static errors), bounded
  secret-free ``requested_by``, and positive whole expiry seconds (default 24h,
  maximum 30 days). The request starts ``pending`` with UTC ``requested_at``
  and ``expires_at = now + expiry``; a ``proposed`` audit event is appended
  atomically.
- ``approve_request(tenant_id, request_id, *, approver, now=None)`` requires an
  own-tenant pending unexpired request and a distinct approver: identity
  comparison is trimmed/case-folded and the requester cannot approve their own
  request (``EnvPromotionSeparationError``). Approvals at/after ``expires_at``
  fail with ``EnvPromotionExpiredError`` and computed pending status is
  ``expired`` at ``now >= expires_at``. ``deny_request(... approver, reason)``
  requires distinct decision actor, bounded secret-free reason, own-tenant
  pending unexpired request and records a denied decision/event. Decisions are
  final (repeats/conflicts raise safe conflict errors without mutation);
  foreign and missing ids raise the same generic not-found error.
- Reads are tenant-filtered: ``get_request`` returns the public record with all
  lifecycle fields and chronological immutable ``audit_events`` or None
  (foreign/missing alike); ``list_requests`` supports status/source/target
  filters with computed expiry status and bounded limit/offset;
  ``list_events`` exposes chronological tenant-scoped audit events. Public
  records include ``status`` (``pending``/``expired``/``approved``/``denied``),
  checklist attestations, attested_by/at, requester/approver decision metadata,
  requester/requested/expiry/decision UTC timestamps, ``deployment_performed``
  (always False) and ``external_calls`` (always 0). SQLite triggers retain
  request rows, reject immutable-field/illegal-state updates and reject any
  UPDATE/DELETE of event rows. Actor/reason text is bounded/control-free and
  rejects password/token/cookie/Bearer/private-key-style secret patterns;
  validation/storage errors never echo input values, secrets or paths.

Synthetic local SQLite fixtures only. ``NOT YET READY FOR PILOTS`` retained.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, timezone
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

REQUESTS_TABLE = 'pilot_env_promotion_requests'
EVENTS_TABLE = 'pilot_env_promotion_events'
ENVIRONMENTS = ('sandbox', 'staging', 'production')
ENVIRONMENT_RANK = {name: index for index, name in enumerate(ENVIRONMENTS)}
ALLOWED_PROMOTIONS = (('sandbox', 'staging'), ('staging', 'production'))
REQUIRED_CHECKLIST = (
    'backup_verified',
    'monitoring_ready',
    'rollback_plan',
    'security_review',
    'tests_passed',
)
REQUEST_ID_PREFIX = 'prm_'
REQUEST_ID_PATTERN = r'^prm_[0-9a-f]{24}$'
_REQUEST_ID_RE = re.compile(REQUEST_ID_PATTERN)
RAW_STATES = ('pending', 'approved', 'denied')
STATUS_VALUES = ('pending', 'expired', 'approved', 'denied')
EVENT_ACTIONS = ('proposed', 'approved', 'denied')
DEFAULT_EXPIRY_SECONDS = 24 * 3600
MAX_EXPIRY_SECONDS = 30 * 24 * 3600
MAX_TENANT_ID_LENGTH = 200
MAX_ACTOR_CHARS = 254
MAX_REASON_CHARS = 500
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_OFFSET = 100_000

_DATE_ONLY_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|session|otp|bearer|'
    r'signature)\s*[:=])|'
    r'^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|'
    r'pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----|'
    r'\bwhsec_[A-Za-z0-9_]+'
)

_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {REQUESTS_TABLE} (
    tenant_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    source_environment TEXT NOT NULL CHECK(source_environment IN ('sandbox','staging','production')),
    target_environment TEXT NOT NULL CHECK(target_environment IN ('sandbox','staging','production')),
    checklist TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    requested_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','approved','denied')),
    decided_by TEXT,
    decided_at REAL,
    decision_reason TEXT,
    PRIMARY KEY(tenant_id, request_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_env_promotion_requests_tenant
    ON {REQUESTS_TABLE}(tenant_id, requested_at DESC, request_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('proposed','approved','denied')),
    actor TEXT NOT NULL,
    at REAL NOT NULL,
    detail TEXT NOT NULL,
    FOREIGN KEY(tenant_id, request_id)
        REFERENCES {REQUESTS_TABLE}(tenant_id, request_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_env_promotion_events_request
    ON {EVENTS_TABLE}(tenant_id, request_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_env_promotion_requests_no_delete
    BEFORE DELETE ON {REQUESTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot environment promotion requests are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_env_promotion_requests_immutable
    BEFORE UPDATE ON {REQUESTS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.request_id IS NOT OLD.request_id
      OR NEW.source_environment IS NOT OLD.source_environment
      OR NEW.target_environment IS NOT OLD.target_environment
      OR NEW.checklist IS NOT OLD.checklist
      OR NEW.requested_by IS NOT OLD.requested_by
      OR NEW.requested_at IS NOT OLD.requested_at
      OR NEW.expires_at IS NOT OLD.expires_at
    BEGIN SELECT RAISE(ABORT, 'pilot environment promotion request fields are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_env_promotion_requests_transition
    BEFORE UPDATE OF status ON {REQUESTS_TABLE}
    WHEN NOT (OLD.status = 'pending' AND NEW.status IN ('approved','denied'))
    BEGIN SELECT RAISE(ABORT, 'pilot environment promotion invalid request transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_env_promotion_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot environment promotion events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_env_promotion_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot environment promotion events are append-only'); END;
"""


class EnvPromotionError(ValueError):
    """Fixed, secret-free environment-promotion error base."""

    status = 400
    code = 'env_promotion_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class EnvPromotionValidationError(EnvPromotionError):
    status = 422
    code = 'env_promotion_validation_error'


class EnvPromotionNotFoundError(EnvPromotionError):
    status = 404
    code = 'env_promotion_not_found'


class EnvPromotionConflictError(EnvPromotionError):
    status = 409
    code = 'env_promotion_conflict'


class EnvPromotionExpiredError(EnvPromotionError):
    status = 409
    code = 'env_promotion_expired'


class EnvPromotionSeparationError(EnvPromotionError):
    status = 409
    code = 'env_promotion_separation_required'


class EnvPromotionStorageError(EnvPromotionError):
    status = 503
    code = 'env_promotion_storage_unavailable'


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
        raise EnvPromotionValidationError('A valid tenant_id is required')
    return tenant_id


def _clean_request_id(request_id):
    if (
        not isinstance(request_id, str)
        or not request_id
        or len(request_id) > 64
        or request_id != request_id.strip()
        or _has_control(request_id)
        or _REQUEST_ID_RE.fullmatch(request_id) is None
    ):
        raise EnvPromotionValidationError('Promotion request id is invalid')
    return request_id


def _clean_environment(value, label):
    if not isinstance(value, str):
        raise EnvPromotionValidationError(
            f'{label} must be sandbox, staging or production')
    if _has_control(value):
        raise EnvPromotionValidationError(
            f'{label} must be sandbox, staging or production')
    cleaned = value.strip().lower()
    if cleaned not in ENVIRONMENTS:
        raise EnvPromotionValidationError(
            f'{label} must be sandbox, staging or production')
    return cleaned


def validate_promotion_transition(source_environment, target_environment):
    """Validate named allowlist + strict adjacent forward promotion only."""
    source = _clean_environment(source_environment, 'source_environment')
    target = _clean_environment(target_environment, 'target_environment')
    if source == target:
        raise EnvPromotionValidationError(
            'source and target environments must differ')
    if ENVIRONMENT_RANK[target] < ENVIRONMENT_RANK[source]:
        raise EnvPromotionValidationError(
            'Promotion cannot downgrade to a lower environment')
    if (source, target) not in ALLOWED_PROMOTIONS:
        raise EnvPromotionValidationError(
            'Promotion must move to the next environment in order')
    return source, target


def _clean_checklist(checklist):
    if not isinstance(checklist, Mapping):
        raise EnvPromotionValidationError(
            'checklist must be an object of required attestations')
    for key, value in checklist.items():
        if not isinstance(key, str) or key not in REQUIRED_CHECKLIST:
            raise EnvPromotionValidationError('Unknown checklist attestation')
        if type(value) is not bool:
            raise EnvPromotionValidationError(
                'Checklist attestations must be boolean true')
        if value is not True:
            raise EnvPromotionValidationError(
                'All required checklist attestations must be true')
    if any(key not in checklist for key in REQUIRED_CHECKLIST):
        raise EnvPromotionValidationError(
            'All required checklist attestations must be provided')
    return {key: True for key in REQUIRED_CHECKLIST}


def _clean_actor(actor, label):
    if not isinstance(actor, str) or not actor.strip():
        raise EnvPromotionValidationError(f'{label} is required')
    cleaned = actor.strip()
    if len(cleaned) > MAX_ACTOR_CHARS or _has_control(cleaned) or _SECRET_TEXT.search(cleaned):
        raise EnvPromotionValidationError(f'{label} is invalid')
    return cleaned


def _clean_reason(reason):
    if not isinstance(reason, str) or not reason.strip():
        raise EnvPromotionValidationError('Decision reason is required')
    cleaned = reason.strip()
    if len(cleaned) > MAX_REASON_CHARS or _has_control(cleaned) or _SECRET_TEXT.search(cleaned):
        raise EnvPromotionValidationError('Decision reason is invalid')
    return cleaned


def _clean_expiry(value):
    if type(value) is not int or not 1 <= value <= MAX_EXPIRY_SECONDS:
        raise EnvPromotionValidationError(
            f'expires_in_seconds must be an integer from 1 to {MAX_EXPIRY_SECONDS}')
    return int(value)


def _coerce_datetime(value, message):
    if isinstance(value, bool) or value is None:
        raise EnvPromotionValidationError(message)
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise EnvPromotionValidationError(message)
        try:
            return value.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            raise EnvPromotionValidationError(message) from None
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise EnvPromotionValidationError(message)
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise EnvPromotionValidationError(message) from None
    if isinstance(value, str):
        if _has_control(value):
            raise EnvPromotionValidationError(message)
        cleaned = value.strip()
        if not cleaned or len(cleaned) > 64:
            raise EnvPromotionValidationError(message)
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
            raise EnvPromotionValidationError(message) from None
    raise EnvPromotionValidationError(message)


def _iso(dt):
    return None if dt is None else dt.astimezone(timezone.utc).isoformat()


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


def _event_public(row):
    return {
        'event_id': int(row['event_id']),
        'tenant_id': row['tenant_id'],
        'request_id': row['request_id'],
        'action': row['action'],
        'actor': row['actor'],
        'at': _iso_epoch(row['at']),
        'detail': json.loads(row['detail']),
    }


def _record_public(row, event_rows, now_epoch):
    raw_status = row['status']
    if raw_status == 'pending' and now_epoch >= float(row['expires_at']):
        status = 'expired'
    else:
        status = raw_status
    return {
        'tenant_id': row['tenant_id'],
        'request_id': row['request_id'],
        'source_environment': row['source_environment'],
        'target_environment': row['target_environment'],
        'checklist': json.loads(row['checklist']),
        'attested_by': row['requested_by'],
        'attested_at': _iso_epoch(row['requested_at']),
        'requested_by': row['requested_by'],
        'requested_at': _iso_epoch(row['requested_at']),
        'expires_at': _iso_epoch(row['expires_at']),
        'status': status,
        'is_pending': status == 'pending',
        'is_expired': status == 'expired',
        'is_approved': status == 'approved',
        'is_denied': status == 'denied',
        'decided_by': row['decided_by'],
        'decided_at': _iso_epoch(row['decided_at']),
        'decision_reason': row['decision_reason'],
        'deployment_performed': False,
        'external_calls': 0,
        'audit_events': [_event_public(event) for event in event_rows],
    }


class PilotEnvironmentPromotionStore:
    """Tenant-scoped environment promotion request + approval ledger."""

    def __init__(self, path, *, default_expiry_seconds=DEFAULT_EXPIRY_SECONDS,
                 now=None, id_generator=None):
        if (type(default_expiry_seconds) is not int
                or not 1 <= default_expiry_seconds <= MAX_EXPIRY_SECONDS):
            raise EnvPromotionValidationError(
                f'default_expiry_seconds must be an integer from 1 to {MAX_EXPIRY_SECONDS}')
        if now is not None and not callable(now):
            raise EnvPromotionValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise EnvPromotionValidationError('id_generator must be callable')
        self.default_expiry_seconds = default_expiry_seconds
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._lock = threading.RLock()
        self._closed = False
        try:
            if not self._memory:
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA foreign_keys=ON')
            self._db.execute('PRAGMA busy_timeout=5000')
            self._db.executescript(_SCHEMA_SQL)
            self._db.commit()
        except (OSError, ValueError, sqlite3.Error):
            try:
                if getattr(self, '_db', None) is not None:
                    self._db.close()
            except sqlite3.Error:
                pass
            raise EnvPromotionStorageError(
                'Promotion storage unavailable') from None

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
                self._db.close()
            except sqlite3.Error:
                pass

    def _require_open_locked(self):
        if self._closed:
            raise EnvPromotionStorageError('Promotion storage unavailable')

    def _timestamp(self, now=None):
        if now is None:
            try:
                value = self._now()
            except Exception:
                raise EnvPromotionValidationError(
                    'Promotion clock is invalid') from None
        else:
            value = now
        return _coerce_datetime(
            value, 'Promotion date/clock is invalid')

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    def _new_id(self):
        if self._id_generator is None:
            return REQUEST_ID_PREFIX + secrets.token_hex(12)
        try:
            value = self._id_generator(REQUEST_ID_PREFIX)
        except Exception:
            raise EnvPromotionValidationError(
                'Promotion request id generator is invalid') from None
        if not isinstance(value, str) or _REQUEST_ID_RE.fullmatch(value) is None:
            raise EnvPromotionValidationError(
                'Promotion request id generator is invalid')
        return value

    def _fetch_request_row_locked(self, tenant_id, request_id):
        try:
            return self._db.execute(
                f'SELECT * FROM {REQUESTS_TABLE}'
                ' WHERE tenant_id=? AND request_id=?',
                (tenant_id, request_id)).fetchone()
        except sqlite3.Error:
            raise EnvPromotionStorageError(
                'Promotion storage unavailable') from None

    def _fetch_events_locked(self, tenant_id, request_id=None):
        try:
            if request_id is None:
                return self._db.execute(
                    f'SELECT * FROM {EVENTS_TABLE} WHERE tenant_id=?'
                    ' ORDER BY event_id ASC', (tenant_id,)).fetchall()
            return self._db.execute(
                f'SELECT * FROM {EVENTS_TABLE}'
                ' WHERE tenant_id=? AND request_id=? ORDER BY event_id ASC',
                (tenant_id, request_id)).fetchall()
        except sqlite3.Error:
            raise EnvPromotionStorageError(
                'Promotion storage unavailable') from None

    def _append_event_locked(self, tenant_id, request_id, action, actor, at,
                             detail):
        payload = json.dumps(
            detail, sort_keys=True, separators=(',', ':'),
            allow_nan=False, ensure_ascii=False)
        try:
            self._db.execute(
                f'INSERT INTO {EVENTS_TABLE}'
                '(tenant_id,request_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, request_id, action, actor, at, payload))
        except sqlite3.Error:
            raise EnvPromotionStorageError(
                'Promotion storage unavailable') from None

    def _load_record_locked(self, tenant_id, request_id, now_epoch):
        row = self._fetch_request_row_locked(tenant_id, request_id)
        if row is None:
            return None
        events = self._fetch_events_locked(tenant_id, request_id)
        return _record_public(row, events, now_epoch)

    def submit_request(self, tenant_id, *, source_environment,
                       target_environment, checklist, requested_by,
                       expires_in_seconds=None, now=None):
        """Submit one pending own-tenant environment promotion request."""
        tenant_id = _clean_tenant_id(tenant_id)
        source, target = validate_promotion_transition(
            source_environment, target_environment)
        checklist = _clean_checklist(checklist)
        requested_by = _clean_actor(requested_by, 'requested_by')
        expiry = (self.default_expiry_seconds if expires_in_seconds is None
                  else _clean_expiry(expires_in_seconds))
        current_dt = self._timestamp(now)
        current = current_dt.timestamp()
        expires_at = current + expiry
        checklist_json = json.dumps(
            checklist, sort_keys=True, separators=(',', ':'))
        with self._lock:
            self._require_open_locked()
            for _attempt in range(5):
                request_id = self._new_id()
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    existing = self._db.execute(
                        f'SELECT 1 FROM {REQUESTS_TABLE}'
                        ' WHERE tenant_id=? AND request_id=?',
                        (tenant_id, request_id)).fetchone()
                    if existing is not None:
                        self._rollback_quietly()
                        continue
                    self._db.execute(
                        f'INSERT INTO {REQUESTS_TABLE}'
                        '(tenant_id,request_id,source_environment,'
                        ' target_environment,checklist,requested_by,'
                        ' requested_at,expires_at,status,decided_by,'
                        ' decided_at,decision_reason)'
                        " VALUES(?,?,?,?,?,?,?,?,'pending',NULL,NULL,NULL)",
                        (tenant_id, request_id, source, target,
                         checklist_json, requested_by, current, expires_at))
                    self._append_event_locked(
                        tenant_id, request_id, 'proposed', requested_by,
                        current, {
                            'source_environment': source,
                            'target_environment': target,
                            'checklist': list(REQUIRED_CHECKLIST),
                            'expires_at': _iso_epoch(expires_at),
                        })
                    self._db.commit()
                except EnvPromotionError:
                    self._rollback_quietly()
                    raise
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise EnvPromotionStorageError(
                        'Promotion storage unavailable') from None
                return self._load_record_locked(
                    tenant_id, request_id, current)
        raise EnvPromotionStorageError('Could not allocate promotion request id')

    def get_request(self, tenant_id, request_id, *, now=None):
        tenant_id = _clean_tenant_id(tenant_id)
        request_id = _clean_request_id(request_id)
        current = self._timestamp(now).timestamp()
        with self._lock:
            self._require_open_locked()
            return self._load_record_locked(tenant_id, request_id, current)

    def list_requests(self, tenant_id, *, status=None, source_environment=None,
                      target_environment=None, limit=DEFAULT_LIST_LIMIT,
                      offset=0, now=None):
        tenant_id = _clean_tenant_id(tenant_id)
        if source_environment is not None:
            source_environment = _clean_environment(
                source_environment, 'source_environment')
        if target_environment is not None:
            target_environment = _clean_environment(
                target_environment, 'target_environment')
        if status is not None and status not in STATUS_VALUES:
            raise EnvPromotionValidationError('Invalid promotion request status')
        limit = _clamp_limit(limit)
        offset = _clamp_offset(offset)
        current = self._timestamp(now).timestamp()
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if source_environment is not None:
            clauses.append('source_environment=?')
            params.append(source_environment)
        if target_environment is not None:
            clauses.append('target_environment=?')
            params.append(target_environment)
        query = (f'SELECT * FROM {REQUESTS_TABLE} WHERE ' + ' AND '.join(clauses)
                 + ' ORDER BY requested_at DESC, request_id DESC')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
                records = []
                for row in rows:
                    events = self._fetch_events_locked(
                        tenant_id, row['request_id'])
                    record = _record_public(row, events, current)
                    if status is not None and record['status'] != status:
                        continue
                    records.append(record)
            except EnvPromotionError:
                raise
            except sqlite3.Error:
                raise EnvPromotionStorageError(
                    'Promotion storage unavailable') from None
        return records[offset:offset + limit]

    def list_events(self, tenant_id, *, request_id=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if request_id is not None:
            request_id = _clean_request_id(request_id)
        limit = _clamp_limit(limit)
        offset = _clamp_offset(offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if request_id is not None:
            clauses.append('request_id=?')
            params.append(request_id)
        params.extend([limit, offset])
        query = (f'SELECT * FROM {EVENTS_TABLE} WHERE ' + ' AND '.join(clauses)
                 + ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        with self._lock:
            self._require_open_locked()
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise EnvPromotionStorageError(
                    'Promotion storage unavailable') from None
        return [_event_public(row) for row in rows]

    def approve_request(self, tenant_id, request_id, *, approver, now=None):
        tenant_id = _clean_tenant_id(tenant_id)
        request_id = _clean_request_id(request_id)
        approver = _clean_actor(approver, 'approver')
        current_dt = self._timestamp(now)
        current = current_dt.timestamp()
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_request_row_locked(tenant_id, request_id)
                if row is None:
                    self._rollback_quietly()
                    raise EnvPromotionNotFoundError('Promotion request not found')
                if row['status'] != 'pending':
                    self._rollback_quietly()
                    raise EnvPromotionConflictError(
                        'Promotion request is not pending')
                if current >= float(row['expires_at']):
                    self._rollback_quietly()
                    raise EnvPromotionExpiredError(
                        'Promotion approval request has expired')
                if approver.casefold() == row['requested_by'].casefold():
                    self._rollback_quietly()
                    raise EnvPromotionSeparationError(
                        'Requester cannot approve their own promotion request')
                self._db.execute(
                    f'UPDATE {REQUESTS_TABLE} SET status=?, decided_by=?,'
                    ' decided_at=?, decision_reason=?'
                    ' WHERE tenant_id=? AND request_id=?',
                    ('approved', approver, current, None, tenant_id, request_id))
                self._append_event_locked(
                    tenant_id, request_id, 'approved', approver, current, {
                        'source_environment': row['source_environment'],
                        'target_environment': row['target_environment'],
                    })
                self._db.commit()
            except EnvPromotionError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise EnvPromotionStorageError(
                    'Promotion storage unavailable') from None
            return self._load_record_locked(tenant_id, request_id, current)

    def deny_request(self, tenant_id, request_id, *, approver, reason,
                     now=None):
        tenant_id = _clean_tenant_id(tenant_id)
        request_id = _clean_request_id(request_id)
        approver = _clean_actor(approver, 'approver')
        reason = _clean_reason(reason)
        current_dt = self._timestamp(now)
        current = current_dt.timestamp()
        with self._lock:
            self._require_open_locked()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_request_row_locked(tenant_id, request_id)
                if row is None:
                    self._rollback_quietly()
                    raise EnvPromotionNotFoundError('Promotion request not found')
                if row['status'] != 'pending':
                    self._rollback_quietly()
                    raise EnvPromotionConflictError(
                        'Promotion request is not pending')
                if current >= float(row['expires_at']):
                    self._rollback_quietly()
                    raise EnvPromotionExpiredError(
                        'Promotion approval request has expired')
                if approver.casefold() == row['requested_by'].casefold():
                    self._rollback_quietly()
                    raise EnvPromotionSeparationError(
                        'Requester cannot deny their own promotion request')
                self._db.execute(
                    f'UPDATE {REQUESTS_TABLE} SET status=?, decided_by=?,'
                    ' decided_at=?, decision_reason=?'
                    ' WHERE tenant_id=? AND request_id=?',
                    ('denied', approver, current, reason, tenant_id, request_id))
                self._append_event_locked(
                    tenant_id, request_id, 'denied', approver, current, {
                        'reason': reason,
                        'source_environment': row['source_environment'],
                        'target_environment': row['target_environment'],
                    })
                self._db.commit()
            except EnvPromotionError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise EnvPromotionStorageError(
                    'Promotion storage unavailable') from None
            return self._load_record_locked(tenant_id, request_id, current)

"""Tenant-scoped pilot fatigue management plan registry backend (A396, stdlib only).

Audit of existing pilot modules before adding this module (2026-12-22):
- ``pilot_fatigue_records.py`` (A385) stores immutable driver duty/rest period
  records with caller-supplied max-duty/min-rest thresholds, overlap rejection,
  compliance flags and period history. It has no fatigue management plan
  metadata (plan/subject/site/rotation labels, subject kind allowlist, review
  interval days or draft/active/suspended/archived plan lifecycle). This module
  does not import, call, duplicate or edit A385 period/threshold evaluation and
  makes no medical/legal/regulatory compliance claim.
- ``pilot_shift_roster.py`` (A371) stores roster shift intervals, hours and
  same-driver overlap; ``pilot_driver_registry.py`` (A363) stores driver labels,
  licence labels/classes/expiry metadata and active/suspended/inactive status;
  ``pilot_vehicle_registry.py`` (A358) stores vehicle metadata; ``pilot_shift_
  handovers.py`` (A382) stores shift handover summaries/open risks/fuel notes
  with submit/acknowledge flow; ``pilot_permits.py`` (A373) stores label-only
  permit records. None stores fatigue management plans, subject-kind plan
  metadata, review interval days or draft/active/suspended/archived plan
  lifecycle with append-only plan audit events.
- Repo-wide grep found no existing fatigue management plan capability and the
  paths ``corridor_lifeline/pilot_fatigue_plans.py`` and
  ``tests/test_pilot_fatigue_plans.py`` were free on origin. A396 therefore
  adds ONE new standalone backend module + NEW synthetic tests only, without
  editing ``mining_server.py``, ``scripts/atlasiq``, OpenAPI, frontend/UI/
  styles/templates or any other lane's files. It composes only the existing
  private-SQLite ``prepare_private_sqlite`` (0600 file / 0700 directory)
  pattern, tenant isolation, bounded opaque labels, immutable-retained records,
  append-only audit triggers, aware UTC timestamps and fixed secret-free errors.

Honesty boundary (caller-supplied synthetic labels/metadata only):
Every plan/subject/site/rotation label, subject-kind category, review interval
days and actor is caller-supplied synthetic input. This module stores
label-only plan metadata and status history only. ``subject_kind`` is a
synthetic category allowlist and never verifies a real person/role; plan
status and review interval days are caller-supplied plan metadata only and are
NEVER medical advice, legal/regulatory compliance certification, employment-law
approval, fitness-for-duty or fatigue-risk determination, and no telematics,
GPS, live monitoring, device, provider, network or external call is used. No
person names beyond opaque labels, contacts, emails, phone numbers, addresses,
licence numbers, dates of birth, prices, costs, currencies, free-text notes or
secret values are accepted, stored or generated. Public records carry explicit
honesty flags: ``caller_supplied_only=True``, ``record_source=
'caller_supplied_synthetic'``, ``legal_regulatory_compliance_claimed=False``,
``telematics_data_used=False`` and ``external_calls=0``. Synthetic temp SQLite/
in-memory fixtures only. **NOT YET READY FOR PILOTS** retained.

Public contract:
- Constants: ``FATIGUE_PLAN_FORMAT='atlasiq-pilot-fatigue-plan'``,
  ``FATIGUE_PLAN_VERSION=1``, ``RECORDS_TABLE='pilot_fatigue_plans'``,
  ``EVENTS_TABLE='pilot_fatigue_plan_events'``,
  ``FATIGUE_PLAN_ID_PREFIX='fpl_'``,
  ``FATIGUE_PLAN_ID_PATTERN=r'^fpl_[0-9a-f]{24}$'``,
  ``FATIGUE_PLAN_STATUSES=('draft','active','suspended','archived')``,
  ``LEGAL_TRANSITIONS={'draft':('active','archived'),'active':('suspended',
  'archived'),'suspended':('active','archived'),'archived':()}``,
  ``SUBJECT_KINDS=('driver','operator','crew','roster','other')``,
  ``EVENT_ACTIONS=('plan_created','status_changed')``,
  ``FATIGUE_PLAN_SOURCE='caller_supplied_synthetic'``,
  ``MIN_REVIEW_INTERVAL_DAYS=1``, ``MAX_REVIEW_INTERVAL_DAYS=365``,
  ``CALLER_SUPPLIED_ONLY_NOTICE=...`` and label/query bounds.
- ``PilotFatiguePlanRegistry(path, *, now=None, id_generator=None)`` (aliases
  ``FatiguePlanRegistry``/``PilotFatiguePlanStore``/``FatiguePlanStore``)
  stores own-tenant plans and append-only audit events in private SQLite tables
  ``pilot_fatigue_plans`` and ``pilot_fatigue_plan_events`` via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``
  supported; context manager; idempotent close; invalid/empty/directory/
  symlink paths rejected safely; closed stores refuse work). Future coordinated
  wiring should pass the existing private ``pilot.sqlite3`` path so existing
  private backup/restore snapshots include both tables without adding a new
  database file. Schema has no contact/email/phone/person-name/customer/
  compliance-certification/medical/price/cost/currency/GPS/telematics/device/
  provider/tracking/free-text-note/secret/password/token columns. SQLite
  triggers reject DELETE and every UPDATE of plan rows except legal lifecycle
  transitions preserving immutable identity/plan fields, revision +1 and
  nondecreasing updated/status-change timestamps; event rows reject UPDATE/
  DELETE (append-only immutable/retained).
- ``create_plan(tenant_id, *, plan_label, subject_label, site_label,
  rotation_label, subject_kind, review_interval_days, actor=None, at=None,
  plan_id=None, **extra)`` (alias ``create_fatigue_plan``) validates opaque
  bounded secret/PII-free ASCII labels (plan/subject/site/rotation labels <=128
  chars; rejects whitespace, @/email/URLs, free text, controls, non-strings,
  overlong and secret-like values fixed secret-free), ``subject_kind`` in
  ``SUBJECT_KINDS`` (synthetic category only), strict integer
  ``review_interval_days`` 1..365 (never bool/float/string; caller-supplied
  plan interval only, no legal/medical rule inferred), bounded actor (default
  ``system``; opaque label only), injected/explicit aware ``at`` and optional
  explicit ``fpl_`` id. Extra fields are rejected fixed ``Unsupported fields
  are not accepted``. Generates ``fpl_``+24 lowercase hex ids via optional
  deterministic ``id_generator(prefix)`` with bounded collision retry; explicit
  duplicate id in the caller tenant raises
  ``FatiguePlanConflictError('Fatigue plan already exists')`` with no mutation;
  same ids/labels/kinds/intervals may exist independently across tenants.
  Atomically inserts one ``draft`` plan (revision 1) plus one ``plan_created``
  audit event; failures write neither record nor event. Public keys:
  ``plan_id``, ``tenant_id``, ``plan_label``, ``subject_label``, ``site_label``,
  ``rotation_label``, ``subject_kind``, ``review_interval_days``, ``status``,
  ``is_draft``, ``is_active``, ``is_suspended``, ``is_archived``, ``created_at``,
  ``created_by``, ``updated_at``, ``updated_by``, ``status_changed_at``,
  ``activated_at``, ``suspended_at``, ``archived_at``, ``revision``,
  ``record_source``, ``caller_supplied_only=True``,
  ``legal_regulatory_compliance_claimed=False``, ``telematics_data_used=False``
  and ``external_calls=0``.
- Lifecycle: only ``draft -> active``, ``draft -> archived``,
  ``active -> suspended``, ``active -> archived``, ``suspended -> active``
  (reactivate) and ``suspended -> archived`` are legal; ``archived`` is
  terminal; same-status/repeat/illegal transitions raise fixed
  ``FatiguePlanStateError('Invalid fatigue plan status transition')`` with no
  mutation. ``update_status(tenant_id, plan_id, status, *, actor=None, at=None,
  **extra)`` plus convenience ``activate_plan``, ``suspend_plan``,
  ``reactivate_plan``, ``archive_plan`` (aliases ``activate``, ``suspend``,
  ``reactivate``, ``archive``) require the transition timestamp (explicit aware
  ``at`` or injected clock) not to precede the plan's previous
  ``updated_at``/``status_changed_at`` (fixed
  ``FatiguePlanStateError('Fatigue plan update time cannot precede the previous
  update')``), increment revision, update updated/status-change metadata and
  latest activation/suspension/archive milestone, and atomically append one
  ``status_changed`` event with ``from_status``/``to_status``/``revision``.
  Missing/foreign ids raise generic
  ``FatiguePlanNotFoundError('Fatigue plan not found')``.
- ``get_plan(tenant_id, plan_id)`` (alias ``get_fatigue_plan``) returns own
  public record or ``None`` for missing/foreign ids. ``list_plans(tenant_id, *,
  status=None, subject_kind=None, plan_label=None, subject_label=None,
  site_label=None, rotation_label=None, limit=200, offset=0)`` (alias
  ``list_fatigue_plans``) returns ``{'items', 'count'}`` ordered
  ``created_at DESC, plan_id ASC`` with validated optional status/kind/label
  filters (labels case-insensitively keyed) and strict bounded pagination
  (limit 1..500, offset 0..100000).
- ``list_events(tenant_id, *, plan_id=None, action=None, limit=200, offset=0)``
  (aliases ``list_history``/``list_audit``) returns own-tenant chronological
  append-only audit events ``{'items', 'count'}`` with fixed keys
  ``event_id``, ``tenant_id``, ``plan_id``, ``action``, ``actor``, ``at``,
  ``detail`` and strict validated filters/pagination. Detail contains only
  structural plan/transition summaries (safe labels, subject kind, review
  interval days, status/revision/source) with no secrets or free text.
- Strict tenant isolation: every record/event read, mutation and list filters
  by own ``tenant_id``; same ids/labels/kinds/intervals/statuses may exist
  independently across tenants; foreign/missing reads return ``None``/empty/
  generic not-found. All validation/secret/conflict/notfound/state/storage/
  clock/id-generator errors are fixed bounded secret-free messages with
  status/code attributes and never echo raw inputs, ids, labels, secrets or
  paths. Injected clock accepts aware datetime/ISO-8601/finite epoch seconds
  normalized UTC microseconds; bad clocks fail closed. Imports only stdlib
  plus ``prepare_private_sqlite``. No network, GPS, telematics, dispatch,
  paging, email, notification, payment, provider, deployment or external call
  occurs. Synthetic data only; **NOT YET READY FOR PILOTS** retained.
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

FATIGUE_PLAN_FORMAT = 'atlasiq-pilot-fatigue-plan'
FATIGUE_PLAN_VERSION = 1
RECORDS_TABLE = 'pilot_fatigue_plans'
EVENTS_TABLE = 'pilot_fatigue_plan_events'
FATIGUE_PLAN_ID_PREFIX = 'fpl_'
FATIGUE_PLAN_ID_BYTES = 12
FATIGUE_PLAN_ID_PATTERN = r'^fpl_[0-9a-f]{24}$'
_FATIGUE_PLAN_ID_RE = re.compile(FATIGUE_PLAN_ID_PATTERN)
FATIGUE_PLAN_STATUSES = ('draft', 'active', 'suspended', 'archived')
LEGAL_TRANSITIONS = {
    'draft': ('active', 'archived'),
    'active': ('suspended', 'archived'),
    'suspended': ('active', 'archived'),
    'archived': (),
}
SUBJECT_KINDS = ('driver', 'operator', 'crew', 'roster', 'other')
EVENT_ACTIONS = ('plan_created', 'status_changed')
FATIGUE_PLAN_SOURCE = 'caller_supplied_synthetic'
CALLER_SUPPLIED_ONLY_NOTICE = (
    'Synthetic caller-supplied fatigue management plan labels and intervals '
    'only; not medical, legal or regulatory compliance certification and not '
    'telematics or live monitoring.'
)
MIN_REVIEW_INTERVAL_DAYS = 1
MAX_REVIEW_INTERVAL_DAYS = 365
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_LENGTH = 128
MAX_ACTOR_LENGTH = 254
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 5

_LABEL_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]*$')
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

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {RECORDS_TABLE} (
    tenant_id TEXT NOT NULL,
    plan_id TEXT NOT NULL,
    plan_label TEXT NOT NULL,
    plan_key TEXT NOT NULL,
    subject_label TEXT NOT NULL,
    subject_key TEXT NOT NULL,
    site_label TEXT NOT NULL,
    site_key TEXT NOT NULL,
    rotation_label TEXT NOT NULL,
    rotation_key TEXT NOT NULL,
    subject_kind TEXT NOT NULL CHECK(subject_kind IN (
        'driver','operator','crew','roster','other')),
    review_interval_days INTEGER NOT NULL CHECK(
        review_interval_days >= 1 AND review_interval_days <= 365),
    status TEXT NOT NULL CHECK(status IN (
        'draft','active','suspended','archived')),
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    status_changed_at TEXT NOT NULL,
    activated_at TEXT,
    suspended_at TEXT,
    archived_at TEXT,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    PRIMARY KEY(tenant_id, plan_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_fatigue_plans_tenant_created
    ON {RECORDS_TABLE}(tenant_id, created_at DESC, plan_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_fatigue_plans_tenant_status
    ON {RECORDS_TABLE}(tenant_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_pilot_fatigue_plans_tenant_site
    ON {RECORDS_TABLE}(tenant_id, site_key, created_at DESC);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    plan_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('plan_created','status_changed')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_fatigue_plan_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_fatigue_plans_no_delete
    BEFORE DELETE ON {RECORDS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot fatigue plans are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fatigue_plans_lifecycle_only
    BEFORE UPDATE ON {RECORDS_TABLE}
    WHEN NOT (
        NEW.tenant_id = OLD.tenant_id
        AND NEW.plan_id = OLD.plan_id
        AND NEW.plan_label = OLD.plan_label
        AND NEW.plan_key = OLD.plan_key
        AND NEW.subject_label = OLD.subject_label
        AND NEW.subject_key = OLD.subject_key
        AND NEW.site_label = OLD.site_label
        AND NEW.site_key = OLD.site_key
        AND NEW.rotation_label = OLD.rotation_label
        AND NEW.rotation_key = OLD.rotation_key
        AND NEW.subject_kind = OLD.subject_kind
        AND NEW.review_interval_days = OLD.review_interval_days
        AND NEW.created_at = OLD.created_at
        AND NEW.created_by = OLD.created_by
        AND NEW.revision = OLD.revision + 1
        AND NEW.updated_at >= OLD.updated_at
        AND NEW.status_changed_at >= OLD.status_changed_at
        AND NEW.updated_at = NEW.status_changed_at
        AND (
            (OLD.status = 'draft' AND NEW.status = 'active'
             AND NEW.activated_at IS NOT NULL
             AND NEW.suspended_at IS OLD.suspended_at
             AND NEW.archived_at IS OLD.archived_at)
            OR
            (OLD.status = 'draft' AND NEW.status = 'archived'
             AND NEW.activated_at IS OLD.activated_at
             AND NEW.suspended_at IS OLD.suspended_at
             AND NEW.archived_at IS NOT NULL)
            OR
            (OLD.status = 'active' AND NEW.status = 'suspended'
             AND NEW.activated_at IS OLD.activated_at
             AND NEW.activated_at IS NOT NULL
             AND NEW.suspended_at IS NOT NULL
             AND NEW.archived_at IS OLD.archived_at)
            OR
            (OLD.status = 'active' AND NEW.status = 'archived'
             AND NEW.activated_at IS OLD.activated_at
             AND NEW.activated_at IS NOT NULL
             AND NEW.suspended_at IS OLD.suspended_at
             AND NEW.archived_at IS NOT NULL)
            OR
            (OLD.status = 'suspended' AND NEW.status = 'active'
             AND NEW.activated_at IS NOT NULL
             AND NEW.suspended_at IS OLD.suspended_at
             AND NEW.suspended_at IS NOT NULL
             AND NEW.archived_at IS OLD.archived_at)
            OR
            (OLD.status = 'suspended' AND NEW.status = 'archived'
             AND NEW.activated_at IS OLD.activated_at
             AND NEW.activated_at IS NOT NULL
             AND NEW.suspended_at IS OLD.suspended_at
             AND NEW.suspended_at IS NOT NULL
             AND NEW.archived_at IS NOT NULL)
        )
    )
    BEGIN SELECT RAISE(ABORT, 'pilot fatigue plans only allow legal lifecycle transitions'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fatigue_plan_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot fatigue plan events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_fatigue_plan_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot fatigue plan events are append-only'); END;
"""


class FatiguePlanError(ValueError):
    """Fixed, secret-free fatigue management plan registry error base."""

    status = 400
    code = 'fatigue_plan_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class FatiguePlanValidationError(FatiguePlanError):
    status = 422
    code = 'fatigue_plan_validation_error'


class FatiguePlanSecretError(FatiguePlanValidationError):
    code = 'fatigue_plan_secret_error'


class FatiguePlanNotFoundError(FatiguePlanError):
    status = 404
    code = 'fatigue_plan_not_found'


class FatiguePlanConflictError(FatiguePlanError):
    status = 409
    code = 'fatigue_plan_conflict'


class FatiguePlanStateError(FatiguePlanError):
    status = 409
    code = 'fatigue_plan_state_error'


class FatiguePlanStorageError(FatiguePlanError):
    status = 503
    code = 'fatigue_plan_storage_unavailable'


def _clean_label(value, label, max_length=MAX_LABEL_LENGTH):
    if (not isinstance(value, str) or not value
            or len(value) > max_length or not _LABEL_RE.fullmatch(value)):
        raise FatiguePlanValidationError(label + ' is invalid')
    if _SECRET_TEXT.search(value):
        raise FatiguePlanSecretError(
            label + ' must not contain secret-like values')
    return value


def _clean_tenant_id(value):
    return _clean_label(value, 'tenant_id', MAX_TENANT_ID_LENGTH)


def _clean_actor(value):
    if value is None:
        return 'system'
    return _clean_label(value, 'actor', MAX_ACTOR_LENGTH)


def _clean_plan_id(value):
    if (not isinstance(value, str)
            or _FATIGUE_PLAN_ID_RE.fullmatch(value) is None):
        raise FatiguePlanValidationError('plan_id is invalid')
    return value


def _validate_status(value):
    if not isinstance(value, str) or value not in FATIGUE_PLAN_STATUSES:
        raise FatiguePlanValidationError(
            'status must be one of: ' + ', '.join(FATIGUE_PLAN_STATUSES))
    return value


def _validate_subject_kind(value):
    if not isinstance(value, str) or value not in SUBJECT_KINDS:
        raise FatiguePlanValidationError(
            'subject_kind must be one of: ' + ', '.join(SUBJECT_KINDS))
    return value


def _clean_review_interval_days(value):
    if (type(value) is not int
            or not MIN_REVIEW_INTERVAL_DAYS <= value
            <= MAX_REVIEW_INTERVAL_DAYS):
        raise FatiguePlanValidationError(
            'review_interval_days must be an integer from %d to %d'
            % (MIN_REVIEW_INTERVAL_DAYS, MAX_REVIEW_INTERVAL_DAYS))
    return value


def _validate_action(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise FatiguePlanValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_QUERY_LIMIT:
        raise FatiguePlanValidationError(
            'limit must be an integer from 1 to %d' % MAX_QUERY_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_QUERY_OFFSET:
        raise FatiguePlanValidationError(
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
        raise FatiguePlanValidationError(label) from None


def _iso(instant):
    return instant.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


class PilotFatiguePlanRegistry:
    """Private SQLite-backed tenant fatigue management plan registry."""

    def __init__(self, path, *, now=None, id_generator=None):
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise FatiguePlanValidationError('path is invalid') from None
        if now is not None and not callable(now):
            raise FatiguePlanValidationError('now must be callable')
        self._now = time.time if now is None else now
        if id_generator is not None and not callable(id_generator):
            raise FatiguePlanValidationError(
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
            raise FatiguePlanStorageError(
                'Fatigue plan registry storage unavailable') from None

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
            raise FatiguePlanStorageError(
                'Fatigue plan registry storage unavailable')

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
                raise FatiguePlanError(
                    'Fatigue plan clock is invalid') from None
            try:
                return _parse_instant(value)
            except ValueError:
                raise FatiguePlanError(
                    'Fatigue plan clock is invalid') from None
        try:
            return _parse_instant(at)
        except ValueError:
            raise FatiguePlanValidationError(
                'at must be a timezone-aware timestamp') from None

    def _new_plan_id(self):
        if self._id_generator is None:
            return (FATIGUE_PLAN_ID_PREFIX
                    + secrets.token_hex(FATIGUE_PLAN_ID_BYTES))
        try:
            value = self._id_generator(FATIGUE_PLAN_ID_PREFIX)
        except Exception:
            raise FatiguePlanError(
                'Fatigue plan id generator is invalid') from None
        if (not isinstance(value, str)
                or _FATIGUE_PLAN_ID_RE.fullmatch(value) is None):
            raise FatiguePlanError('Fatigue plan id generator is invalid')
        return value

    @staticmethod
    def _fetch_locked(db, tenant_id, plan_id):
        try:
            return db.execute(
                'SELECT * FROM ' + RECORDS_TABLE +
                ' WHERE tenant_id=? AND plan_id=?',
                (tenant_id, plan_id)).fetchone()
        except sqlite3.Error:
            raise FatiguePlanStorageError(
                'Fatigue plan registry storage unavailable') from None

    @staticmethod
    def _append_event_locked(db, tenant_id, plan_id, action, actor, at,
                             detail):
        try:
            db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,plan_id,action,actor,at,detail)'
                ' VALUES(?,?,?,?,?,?)',
                (tenant_id, plan_id, action, actor, at,
                 _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise FatiguePlanStorageError(
                'Fatigue plan registry storage unavailable') from None

    @staticmethod
    def _public_record(row):
        status = row['status']
        if status not in FATIGUE_PLAN_STATUSES:
            raise FatiguePlanStorageError(
                'Fatigue plan registry storage unavailable')
        return {
            'plan_id': row['plan_id'],
            'tenant_id': row['tenant_id'],
            'plan_label': row['plan_label'],
            'subject_label': row['subject_label'],
            'site_label': row['site_label'],
            'rotation_label': row['rotation_label'],
            'subject_kind': row['subject_kind'],
            'review_interval_days': int(row['review_interval_days']),
            'status': status,
            'is_draft': status == 'draft',
            'is_active': status == 'active',
            'is_suspended': status == 'suspended',
            'is_archived': status == 'archived',
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'updated_at': row['updated_at'],
            'updated_by': row['updated_by'],
            'status_changed_at': row['status_changed_at'],
            'activated_at': row['activated_at'],
            'suspended_at': row['suspended_at'],
            'archived_at': row['archived_at'],
            'revision': int(row['revision']),
            'record_source': FATIGUE_PLAN_SOURCE,
            'caller_supplied_only': True,
            'legal_regulatory_compliance_claimed': False,
            'telematics_data_used': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise FatiguePlanStorageError(
                'Fatigue plan registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise FatiguePlanStorageError(
                'Fatigue plan registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'plan_id': row['plan_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def create_plan(self, tenant_id, *, plan_label, subject_label, site_label,
                    rotation_label, subject_kind, review_interval_days,
                    actor=None, at=None, plan_id=None, **extra):
        """Create one own-tenant draft fatigue plan plus plan_created event."""
        if extra:
            raise FatiguePlanValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        plan_label = _clean_label(plan_label, 'plan_label')
        subject_label = _clean_label(subject_label, 'subject_label')
        site_label = _clean_label(site_label, 'site_label')
        rotation_label = _clean_label(rotation_label, 'rotation_label')
        subject_kind = _validate_subject_kind(subject_kind)
        review_interval_days = _clean_review_interval_days(
            review_interval_days)
        actor = _clean_actor(actor)
        explicit_id = plan_id is not None
        if explicit_id:
            plan_id = _clean_plan_id(plan_id)
        plan_key = plan_label.casefold()
        subject_key = subject_label.casefold()
        site_key = site_label.casefold()
        rotation_key = rotation_label.casefold()
        detail = {
            'plan_label': plan_label,
            'subject_label': subject_label,
            'site_label': site_label,
            'rotation_label': rotation_label,
            'subject_kind': subject_kind,
            'review_interval_days': review_interval_days,
            'status': 'draft',
            'revision': 1,
            'record_source': FATIGUE_PLAN_SOURCE,
        }
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                candidate = (plan_id if explicit_id
                             else self._new_plan_id())
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    existing = self._fetch_locked(
                        self._db, tenant_id, candidate)
                    if existing is not None:
                        self._db.rollback()
                        if explicit_id:
                            raise FatiguePlanConflictError(
                                'Fatigue plan already exists')
                        continue
                    self._db.execute(
                        'INSERT INTO ' + RECORDS_TABLE +
                        '(tenant_id,plan_id,plan_label,plan_key,'
                        'subject_label,subject_key,site_label,site_key,'
                        'rotation_label,rotation_key,subject_kind,'
                        'review_interval_days,status,created_at,created_by,'
                        'updated_at,updated_by,status_changed_at,'
                        'activated_at,suspended_at,archived_at,revision)'
                        ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'
                        'NULL,NULL,NULL,1)',
                        (tenant_id, candidate, plan_label, plan_key,
                         subject_label, subject_key, site_label, site_key,
                         rotation_label, rotation_key, subject_kind,
                         review_interval_days, 'draft', stamp, actor, stamp,
                         actor, stamp))
                    self._append_event_locked(
                        self._db, tenant_id, candidate, 'plan_created',
                        actor, stamp, detail)
                    row = self._fetch_locked(
                        self._db, tenant_id, candidate)
                    self._db.commit()
                    if row is None:
                        raise FatiguePlanStorageError(
                            'Fatigue plan registry storage unavailable')
                    return self._public_record(row)
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    if explicit_id:
                        raise FatiguePlanConflictError(
                            'Fatigue plan already exists') from None
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise FatiguePlanStorageError(
                        'Fatigue plan registry storage unavailable') from None
                except FatiguePlanError:
                    self._rollback_quietly()
                    raise
            raise FatiguePlanStorageError(
                'Could not allocate fatigue plan id')

    create_fatigue_plan = create_plan

    def get_plan(self, tenant_id, plan_id):
        """Return one own-tenant public fatigue plan or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        plan_id = _clean_plan_id(plan_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(self._db, tenant_id, plan_id)
            return None if row is None else self._public_record(row)

    get_fatigue_plan = get_plan

    def list_plans(self, tenant_id, *, status=None, subject_kind=None,
                   plan_label=None, subject_label=None, site_label=None,
                   rotation_label=None, limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant fatigue plans newest-created first with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _validate_status(status)
        if subject_kind is not None:
            subject_kind = _validate_subject_kind(subject_kind)
        plan_key = None
        if plan_label is not None:
            plan_key = _clean_label(plan_label, 'plan_label').casefold()
        subject_key = None
        if subject_label is not None:
            subject_key = _clean_label(
                subject_label, 'subject_label').casefold()
        site_key = None
        if site_label is not None:
            site_key = _clean_label(site_label, 'site_label').casefold()
        rotation_key = None
        if rotation_label is not None:
            rotation_key = _clean_label(
                rotation_label, 'rotation_label').casefold()
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        for column, value in (
                ('status', status),
                ('subject_kind', subject_kind),
                ('plan_key', plan_key),
                ('subject_key', subject_key),
                ('site_key', site_key),
                ('rotation_key', rotation_key)):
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
                    + ' ORDER BY created_at DESC, plan_id ASC'
                    ' LIMIT ? OFFSET ?', params).fetchall()
            except sqlite3.Error:
                raise FatiguePlanStorageError(
                    'Fatigue plan registry storage unavailable') from None
            return {'items': [self._public_record(row) for row in rows],
                    'count': len(rows)}

    list_fatigue_plans = list_plans

    def update_status(self, tenant_id, plan_id, status, *, actor=None,
                      at=None, **extra):
        """Apply one legal lifecycle transition and append a status event."""
        if extra:
            raise FatiguePlanValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        plan_id = _clean_plan_id(plan_id)
        new_status = _validate_status(status)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_locked(self._db, tenant_id, plan_id)
                if row is None:
                    raise FatiguePlanNotFoundError(
                        'Fatigue plan not found')
                old_status = row['status']
                if new_status not in LEGAL_TRANSITIONS.get(old_status, ()):
                    raise FatiguePlanStateError(
                        'Invalid fatigue plan status transition')
                if (stamp < row['updated_at']
                        or stamp < row['status_changed_at']):
                    raise FatiguePlanStateError(
                        'Fatigue plan update time cannot precede the '
                        'previous update')
                revision = int(row['revision']) + 1
                activated_at = (
                    stamp if new_status == 'active'
                    else row['activated_at'])
                suspended_at = (
                    stamp if new_status == 'suspended'
                    else row['suspended_at'])
                archived_at = (
                    stamp if new_status == 'archived'
                    else row['archived_at'])
                cursor = self._db.execute(
                    'UPDATE ' + RECORDS_TABLE + ' SET status=?, revision=?,'
                    ' updated_at=?, updated_by=?, status_changed_at=?,'
                    ' activated_at=?, suspended_at=?, archived_at=?'
                    ' WHERE tenant_id=? AND plan_id=? AND status=?'
                    ' AND revision=?',
                    (new_status, revision, stamp, actor, stamp, activated_at,
                     suspended_at, archived_at, tenant_id, plan_id,
                     old_status, int(row['revision'])))
                if cursor.rowcount != 1:
                    raise FatiguePlanStorageError(
                        'Fatigue plan registry storage unavailable')
                self._append_event_locked(
                    self._db, tenant_id, plan_id, 'status_changed', actor,
                    stamp, {
                        'from_status': old_status,
                        'to_status': new_status,
                        'revision': revision,
                    })
                updated = self._fetch_locked(self._db, tenant_id, plan_id)
                self._db.commit()
                if updated is None:
                    raise FatiguePlanStorageError(
                        'Fatigue plan registry storage unavailable')
                return self._public_record(updated)
            except sqlite3.Error:
                self._rollback_quietly()
                raise FatiguePlanStorageError(
                    'Fatigue plan registry storage unavailable') from None
            except FatiguePlanError:
                self._rollback_quietly()
                raise

    def activate_plan(self, tenant_id, plan_id, *, actor=None, at=None):
        return self.update_status(
            tenant_id, plan_id, 'active', actor=actor, at=at)

    def suspend_plan(self, tenant_id, plan_id, *, actor=None, at=None):
        return self.update_status(
            tenant_id, plan_id, 'suspended', actor=actor, at=at)

    def reactivate_plan(self, tenant_id, plan_id, *, actor=None, at=None):
        return self.update_status(
            tenant_id, plan_id, 'active', actor=actor, at=at)

    def archive_plan(self, tenant_id, plan_id, *, actor=None, at=None):
        return self.update_status(
            tenant_id, plan_id, 'archived', actor=actor, at=at)

    activate = activate_plan
    suspend = suspend_plan
    reactivate = reactivate_plan
    archive = archive_plan

    def list_events(self, tenant_id, *, plan_id=None, action=None,
                    limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant chronological append-only fatigue plan events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if plan_id is not None:
            plan_id = _clean_plan_id(plan_id)
        if action is not None:
            action = _validate_action(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if plan_id is not None:
            clauses.append('plan_id=?')
            params.append(plan_id)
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
                raise FatiguePlanStorageError(
                    'Fatigue plan registry storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events
    list_audit = list_events


FatiguePlanRegistry = PilotFatiguePlanRegistry
PilotFatiguePlanStore = PilotFatiguePlanRegistry
FatiguePlanStore = PilotFatiguePlanRegistry

__all__ = [
    'CALLER_SUPPLIED_ONLY_NOTICE',
    'DEFAULT_QUERY_LIMIT',
    'EVENTS_TABLE',
    'EVENT_ACTIONS',
    'FATIGUE_PLAN_FORMAT',
    'FATIGUE_PLAN_ID_BYTES',
    'FATIGUE_PLAN_ID_PATTERN',
    'FATIGUE_PLAN_ID_PREFIX',
    'FATIGUE_PLAN_SOURCE',
    'FATIGUE_PLAN_STATUSES',
    'FATIGUE_PLAN_VERSION',
    'FatiguePlanConflictError',
    'FatiguePlanError',
    'FatiguePlanNotFoundError',
    'FatiguePlanRegistry',
    'FatiguePlanSecretError',
    'FatiguePlanStateError',
    'FatiguePlanStorageError',
    'FatiguePlanStore',
    'FatiguePlanValidationError',
    'ID_ALLOCATION_ATTEMPTS',
    'LEGAL_TRANSITIONS',
    'MAX_ACTOR_LENGTH',
    'MAX_LABEL_LENGTH',
    'MAX_QUERY_LIMIT',
    'MAX_QUERY_OFFSET',
    'MAX_REVIEW_INTERVAL_DAYS',
    'MAX_TENANT_ID_LENGTH',
    'MIN_REVIEW_INTERVAL_DAYS',
    'PilotFatiguePlanRegistry',
    'PilotFatiguePlanStore',
    'RECORDS_TABLE',
    'SUBJECT_KINDS',
]

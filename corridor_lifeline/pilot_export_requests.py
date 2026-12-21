"""Tenant-scoped pilot tenant export-request registry backend (A330, stdlib only).

Audit of existing export/backup/retention/audit code before this module
(2026-12-21):
- ``tenant_export_bundle.py`` (A297) builds an in-memory tenant export bundle
  (manifest plus readings/feedback/documents/audit CSVs) behind an
  authenticated principal and holds it in memory; it has NO export-request
  registry, no requested/approved/ready/expired/cancelled lifecycle, no
  approval/self-approval rule, no expiry window or cancellation, and it writes
  no files. This module never calls it and never builds/reads export data.
- ``pilot_backup.py`` snapshots/restores the SQLite data set with a SHA-256
  manifest; ``pilot_backup_drill.py`` is a synthetic restore proof; neither
  tracks tenant export requests.
- ``pilot_retention.py`` (A304) builds/executes retention deletion plans and
  records protected categories; it is deletion planning, not an export-request
  lifecycle.
- ``pilot_diagnostics.py`` (A315) builds a redacted diagnostics snapshot;
  ``pilot_data.py`` stores readings and ``export_readings(tenant_id)``; none
  provides an export-request registry.
- ``pilot_maintenance_jobs.py`` (A318) is a generic scheduled-job/claim
  registry, not an export-request registry. Repo-wide grep found no existing
  export-request lifecycle/manifest-planning registry, so A330 adds ONE new
  standalone module + NEW tests without editing ``mining_server.py``,
  ``tenant_export_bundle.py``, ``pilot_backup.py``, ``pilot_retention.py``,
  ``pilot_diagnostics.py`` or any other lane file.

``PilotExportRequestRegistry(path, *, now=None, id_generator=None)`` stores
two tables in a caller-supplied private SQLite file (``prepare_private_sqlite``
0600; ``:memory:`` supported for local tests; wiring should point it at the
existing private ``pilot.sqlite3`` so the existing backup/restore set covers
it): ``pilot_export_requests`` and append-only
``pilot_export_request_events`` (SQLite no-update/no-delete triggers). All
records are keyed and queried by ``(tenant_id, request_id)``; missing and
foreign-tenant targets return ``None`` or the same generic not-found error
without leaking ids, actors or existence, and same request ids may exist
independently in different tenants.

Lifecycle (strict, injected clock controls expiry):
- ``request_export(tenant_id, *, requested_by, datasets, duration_seconds)``
  validates identifiers, a non-empty unique list/tuple of allowed planning
  datasets (``readings``/``feedback``/``documents``/``audit``) and a positive
  whole-number duration up to ``MAX_REQUEST_DURATION_SECONDS`` (30-day safety
  cap; no default duration is invented). Creates a ``requested`` request and
  append-only ``requested`` event. The request itself never expires before a
  decision.
- ``approve_request(tenant_id, request_id, *, approver)`` only on an own-tenant
  ``requested`` request; rejects ``approver == requested_by`` (no
  self-approval), sets ``approved_by``/``approved_at=now`` and
  ``expires_at = now + duration_seconds``, moves to ``approved`` and appends
  an ``approved`` event. Expired/cancelled/ready requests cannot be approved.
- ``mark_ready(tenant_id, request_id, *, actor)`` only on an own-tenant
  unexpired ``approved`` request: builds the deterministic manifest/checksum
  planning metadata via ``build_manifest_plan`` and stores it with
  ``ready_by``/``ready_at=now``, moves to ``ready`` and appends a ``ready``
  event. Expired requests raise a clear state error; already-ready, requested
  or cancelled requests cannot be marked ready again.
- ``cancel_request(tenant_id, request_id, *, actor)`` cancels an own-tenant
  unexpired ``requested``/``approved``/``ready`` request, recording
  ``cancelled_by``/``cancelled_at`` and a ``cancelled`` event with the previous
  computed status. A repeat cancel on an already cancelled request is
  idempotent (returns the original record, no new event). Expired requests
  cannot be cancelled.
- ``get_request(tenant_id, request_id)`` returns own-tenant public metadata or
  ``None`` for missing/foreign ids. ``list_requests(tenant_id, *, status=None,
  dataset=None, limit=200, offset=0)`` returns own-tenant public records
  newest-first (``requested_at DESC, request_id ASC``) with computed-status
  and dataset filters, bounded pagination. Public ``status`` is computed from
  the injected clock as ``requested``/``approved``/``ready``/``expired``/
  ``cancelled``; stored ``approved``/``ready`` records become ``expired`` once
  ``now >= expires_at`` (exact boundary expired) even for an already-ready
  record, while ``cancelled`` stays cancelled and exposes ``is_expired=False``.
- ``list_events(tenant_id, *, limit=200, offset=0)`` returns own-tenant
  chronological append-only audit records (``requested``/``approved``/
  ``ready``/``cancelled``) containing tenant/request/action/actor/at and safe
  structural detail only.

Deterministic manifest/checksum planning metadata only:
``build_manifest_plan(tenant_id, request_id, *, datasets, requested_at,
approved_at, expires_at, ready_at)`` is a pure function returning metadata for
the planned datasets (fixed planned filename labels, ``content_included:
False``, ``checksum_status: 'not_computed_metadata_only'``), format/version,
``actual_export_performed: False``, ``files_generated: False``,
``checksum_algorithm: 'sha256'``, ``checksum_scope:
'planning_metadata_only'``, ``content_checksums: None`` and a deterministic
``manifest_sha256`` over the canonical JSON payload. It performs no data
export, generates/writes no manifest or export files, computes no content
checksums and makes no external calls; same inputs always produce the same
plan/checksum.

No credentials, passwords, tokens, cookies, secrets or free-text notes are
accepted, generated, stored, logged or echoed: only structured identifiers,
dataset names, numeric times/durations, fixed lifecycle strings and planning
metadata are stored. Errors are fixed generic messages and validate raw input
without echoing it. This module does no logging, network/provider/external
calls, email/webhook sending, deployment or spending. Synthetic tests only;
**NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

REQUESTS_TABLE = 'pilot_export_requests'
EVENTS_TABLE = 'pilot_export_request_events'
REQUEST_ID_PREFIX = 'exp_'
REQUEST_ID_BYTES = 12
REQUEST_ID_PATTERN = r'^exp_[0-9a-f]{24}$'
_REQUEST_ID_RE = re.compile(REQUEST_ID_PATTERN)
EXPORT_DATASETS = ('readings', 'feedback', 'documents', 'audit')
RAW_STATES = ('requested', 'approved', 'ready', 'cancelled')
LIFECYCLE_STATES = ('requested', 'approved', 'ready', 'expired', 'cancelled')
EVENT_ACTIONS = ('requested', 'approved', 'ready', 'cancelled')
MANIFEST_PLAN_FORMAT = 'atlasiq-pilot-export-manifest-plan'
MANIFEST_PLAN_VERSION = 1
CHECKSUM_ALGORITHM = 'sha256'
MAX_REQUEST_DURATION_SECONDS = 30 * 24 * 3600
MAX_ID_LENGTH = 200
MAX_ACTOR_LENGTH = 254
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {REQUESTS_TABLE} (
    tenant_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    datasets TEXT NOT NULL,
    duration_seconds INTEGER NOT NULL CHECK(duration_seconds > 0),
    state TEXT NOT NULL CHECK(state IN ('requested','approved','ready','cancelled')),
    requested_at REAL NOT NULL,
    approved_by TEXT,
    approved_at REAL,
    expires_at REAL,
    ready_by TEXT,
    ready_at REAL,
    manifest_plan TEXT,
    manifest_plan_sha256 TEXT,
    cancelled_by TEXT,
    cancelled_at REAL,
    PRIMARY KEY(tenant_id, request_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_export_requests_tenant
    ON {REQUESTS_TABLE}(tenant_id, requested_at DESC, request_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('requested','approved','ready','cancelled')),
    actor TEXT NOT NULL,
    at REAL NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_export_request_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_export_request_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot export request events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_export_request_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot export request events are append-only'); END;
"""


class ExportRequestError(ValueError):
    """Safe base error for pilot export-request registry operations."""


class ExportRequestValidationError(ExportRequestError):
    """Invalid identifier/dataset/duration/query input (never echoes raw values)."""


class ExportRequestNotFoundError(ExportRequestError):
    """Generic own-tenant request-not-found error (foreign and missing alike)."""


class ExportRequestStateError(ExportRequestError):
    """Requested lifecycle transition is not allowed for the current status."""


class ExportRequestStorageError(ExportRequestError):
    """Private export-request storage is unavailable or failed safely."""


def _clean_text(value, label, max_length):
    if not isinstance(value, str) or not value or value != value.strip():
        raise ExportRequestValidationError(label + " is invalid")
    if len(value) > max_length or any(
            ord(char) < 32 or ord(char) == 127 or char.isspace()
            for char in value):
        raise ExportRequestValidationError(label + " is invalid")
    return value


def _clean_tenant_id(value):
    return _clean_text(value, "tenant_id", MAX_ID_LENGTH)


def _clean_actor(value, label):
    return _clean_text(value, label, MAX_ACTOR_LENGTH)


def _clean_request_id(value):
    if not isinstance(value, str) or not _REQUEST_ID_RE.fullmatch(value):
        raise ExportRequestValidationError("request_id is invalid")
    return value


def _clean_datasets(value):
    if not isinstance(value, (list, tuple)) or not value:
        raise ExportRequestValidationError(
            "datasets must be a non-empty list of unique allowed dataset names")
    cleaned = []
    for item in value:
        if not isinstance(item, str) or item not in EXPORT_DATASETS:
            raise ExportRequestValidationError(
                "datasets must be a non-empty list of unique allowed dataset names")
        if item in cleaned:
            raise ExportRequestValidationError("datasets contains duplicate entries")
        cleaned.append(item)
    return tuple(sorted(cleaned))


def _clean_duration(value):
    if (type(value) is not int or value < 1
            or value > MAX_REQUEST_DURATION_SECONDS):
        raise ExportRequestValidationError(
            "duration_seconds must be an integer from 1 to %d"
            % MAX_REQUEST_DURATION_SECONDS)
    return value


def _clean_limit_offset(limit, offset):
    if (type(limit) is not int or not 1 <= limit <= MAX_QUERY_LIMIT):
        raise ExportRequestValidationError(
            "limit must be an integer from 1 to %d" % MAX_QUERY_LIMIT)
    if (type(offset) is not int or not 0 <= offset <= MAX_QUERY_OFFSET):
        raise ExportRequestValidationError(
            "offset must be an integer from 0 to %d" % MAX_QUERY_OFFSET)
    return limit, offset


def _coerce_finite_number(value, message):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ExportRequestError(message)
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ExportRequestError(message) from None
    if not math.isfinite(number):
        raise ExportRequestError(message)
    return number


def _coerce_clock(value):
    return _coerce_finite_number(value, "Export request clock is invalid")


def _coerce_timestamp(value):
    return _coerce_finite_number(value, "Export request timestamp is invalid")


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


def build_manifest_plan(tenant_id, request_id, *, datasets, requested_at,
                        approved_at, expires_at, ready_at):
    """Return deterministic metadata-only manifest/checksum planning fields.

    No export data is read, no content checksums are computed and no files are
    generated or written. The returned ``manifest_sha256`` is the SHA-256 of
    the canonical JSON planning metadata excluding that checksum field.
    """
    tenant_id = _clean_tenant_id(tenant_id)
    request_id = _clean_request_id(request_id)
    cleaned_datasets = _clean_datasets(datasets)
    requested_at = _coerce_timestamp(requested_at)
    approved_at = _coerce_timestamp(approved_at)
    expires_at = _coerce_timestamp(expires_at)
    ready_at = _coerce_timestamp(ready_at)
    planned_entries = [
        {
            'dataset': name,
            'planned_filename': name + '.csv',
            'content_included': False,
            'checksum_status': 'not_computed_metadata_only',
        }
        for name in cleaned_datasets
    ]
    body = {
        'format': MANIFEST_PLAN_FORMAT,
        'version': MANIFEST_PLAN_VERSION,
        'tenant_id': tenant_id,
        'request_id': request_id,
        'datasets': list(cleaned_datasets),
        'planned_entries': planned_entries,
        'entry_count': len(planned_entries),
        'requested_at': requested_at,
        'approved_at': approved_at,
        'expires_at': expires_at,
        'ready_at': ready_at,
        'checksum_algorithm': CHECKSUM_ALGORITHM,
        'checksum_scope': 'planning_metadata_only',
        'content_checksums': None,
        'actual_export_performed': False,
        'files_generated': False,
    }
    digest = hashlib.sha256(_canonical_json(body).encode('utf-8')).hexdigest()
    return {**body, 'manifest_sha256': digest}


class PilotExportRequestRegistry:
    """Private SQLite-backed tenant-scoped export-request metadata registry."""

    def __init__(self, path, *, now=None, id_generator=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise ExportRequestValidationError('now must be callable')
        self._id_generator = id_generator
        if id_generator is not None and not callable(id_generator):
            raise ExportRequestValidationError('id_generator must be callable')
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
        except (OSError, sqlite3.Error, ValueError):
            try:
                if self._db is not None:
                    self._db.close()
            except Exception:
                pass
            raise ExportRequestStorageError(
                'Export request storage unavailable') from None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def close(self):
        with self._lock:
            self._closed = True
            if getattr(self, '_db', None) is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
                self._db = None

    def _require_open(self):
        if self._closed or getattr(self, '_db', None) is None:
            raise ExportRequestStorageError(
                'Export request storage unavailable')

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    def _now_epoch(self):
        try:
            value = self._now()
        except Exception:
            raise ExportRequestError("Export request clock is invalid") from None
        return _coerce_clock(value)

    def _new_request_id(self):
        if self._id_generator is None:
            return REQUEST_ID_PREFIX + secrets.token_hex(REQUEST_ID_BYTES)
        try:
            value = self._id_generator()
        except Exception:
            raise ExportRequestError(
                "Export request id generator is invalid") from None
        if not isinstance(value, str) or not _REQUEST_ID_RE.fullmatch(value):
            raise ExportRequestError(
                "Export request id generator is invalid")
        return value

    @staticmethod
    def _decode_datasets(raw):
        try:
            datasets = json.loads(raw)
        except (TypeError, ValueError):
            raise ExportRequestStorageError(
                'Export request storage unavailable') from None
        if (not isinstance(datasets, list) or not datasets
                or sorted(datasets) != datasets
                or any(item not in EXPORT_DATASETS for item in datasets)):
            raise ExportRequestStorageError(
                'Export request storage unavailable')
        return datasets

    @classmethod
    def _status_for_row(cls, row, now):
        raw_state = row['state']
        if raw_state not in RAW_STATES:
            raise ExportRequestStorageError(
                'Export request storage unavailable')
        if (raw_state in ('approved', 'ready')
                and row['expires_at'] is not None
                and now >= row['expires_at']):
            return 'expired'
        return raw_state

    @classmethod
    def _public_record(cls, row, now):
        status = cls._status_for_row(row, now)
        datasets = cls._decode_datasets(row['datasets'])
        try:
            manifest_plan = (None if row['manifest_plan'] is None
                             else json.loads(row['manifest_plan']))
        except (TypeError, ValueError):
            raise ExportRequestStorageError(
                'Export request storage unavailable') from None
        if manifest_plan is not None and not isinstance(manifest_plan, dict):
            raise ExportRequestStorageError(
                'Export request storage unavailable')
        return {
            'request_id': row['request_id'],
            'tenant_id': row['tenant_id'],
            'status': status,
            'is_expired': status == 'expired',
            'is_terminal': status in ('expired', 'cancelled'),
            'datasets': datasets,
            'duration_seconds': int(row['duration_seconds']),
            'requested_by': row['requested_by'],
            'requested_at': row['requested_at'],
            'approved_by': row['approved_by'],
            'approved_at': row['approved_at'],
            'expires_at': row['expires_at'],
            'ready_by': row['ready_by'],
            'ready_at': row['ready_at'],
            'manifest_plan': manifest_plan,
            'manifest_plan_sha256': row['manifest_plan_sha256'],
            'cancelled_by': row['cancelled_by'],
            'cancelled_at': row['cancelled_at'],
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise ExportRequestStorageError(
                'Export request storage unavailable') from None
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'request_id': row['request_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, request_id, action, actor, at,
                             detail):
        self._db.execute(
            "INSERT INTO " + EVENTS_TABLE +
            "(tenant_id,request_id,action,actor,at,detail) VALUES(?,?,?,?,?,?)",
            (tenant_id, request_id, action, actor, at,
             _canonical_json(detail)))

    def _fetch_request_locked(self, tenant_id, request_id):
        try:
            return self._db.execute(
                "SELECT * FROM " + REQUESTS_TABLE +
                " WHERE tenant_id=? AND request_id=?",
                (tenant_id, request_id)).fetchone()
        except sqlite3.Error:
            raise ExportRequestStorageError(
                'Export request storage unavailable') from None

    def request_export(self, tenant_id, *, requested_by, datasets,
                       duration_seconds):
        """Create one requested export request (metadata only, no export)."""
        tenant_id = _clean_tenant_id(tenant_id)
        requested_by = _clean_actor(requested_by, "requested_by")
        cleaned_datasets = _clean_datasets(datasets)
        duration = _clean_duration(duration_seconds)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            for _attempt in range(5):
                request_id = self._new_request_id()
                try:
                    self._db.execute("BEGIN IMMEDIATE")
                    self._db.execute(
                        "INSERT INTO " + REQUESTS_TABLE +
                        "(tenant_id,request_id,requested_by,datasets,"
                        "duration_seconds,state,requested_at,approved_by,"
                        "approved_at,expires_at,ready_by,ready_at,"
                        "manifest_plan,manifest_plan_sha256,cancelled_by,"
                        "cancelled_at)"
                        " VALUES(?,?,?,?,?,'requested',?,NULL,NULL,NULL,"
                        "NULL,NULL,NULL,NULL,NULL,NULL)",
                        (tenant_id, request_id, requested_by,
                         _canonical_json(list(cleaned_datasets)), duration,
                         now))
                    self._append_event_locked(
                        tenant_id, request_id, "requested", requested_by, now,
                        {"datasets": list(cleaned_datasets),
                         "duration_seconds": duration})
                    row = self._fetch_request_locked(tenant_id, request_id)
                    self._db.commit()
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise ExportRequestStorageError(
                        'Export request storage unavailable') from None
                return self._public_record(row, now)
        raise ExportRequestStorageError(
            'Could not allocate export request id')

    def get_request(self, tenant_id, request_id):
        """Return own-tenant public metadata or None (foreign/missing alike)."""
        tenant_id = _clean_tenant_id(tenant_id)
        request_id = _clean_request_id(request_id)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            row = self._fetch_request_locked(tenant_id, request_id)
            return None if row is None else self._public_record(row, now)

    def list_requests(self, tenant_id, *, status=None, dataset=None,
                      limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant public request records newest-first."""
        tenant_id = _clean_tenant_id(tenant_id)
        if (status is not None and
                (not isinstance(status, str) or status not in LIFECYCLE_STATES)):
            raise ExportRequestValidationError(
                "status must be one of: " + ", ".join(LIFECYCLE_STATES))
        if dataset is not None and (
                not isinstance(dataset, str) or dataset not in EXPORT_DATASETS):
            raise ExportRequestValidationError(
                "dataset must be one of: " + ", ".join(EXPORT_DATASETS))
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            try:
                rows = self._db.execute(
                    "SELECT * FROM " + REQUESTS_TABLE +
                    " WHERE tenant_id=?"
                    " ORDER BY requested_at DESC, request_id ASC",
                    (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise ExportRequestStorageError(
                    'Export request storage unavailable') from None
            records = [self._public_record(row, now) for row in rows]
            if status is not None:
                records = [item for item in records
                           if item['status'] == status]
            if dataset is not None:
                records = [item for item in records
                           if dataset in item['datasets']]
            page = records[offset:offset + limit]
            return {"items": page, "count": len(page)}

    def list_events(self, tenant_id, *, limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant chronological append-only registry audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    "SELECT * FROM " + EVENTS_TABLE +
                    " WHERE tenant_id=? ORDER BY event_id ASC"
                    " LIMIT ? OFFSET ?",
                    (tenant_id, limit, offset)).fetchall()
            except sqlite3.Error:
                raise ExportRequestStorageError(
                    'Export request storage unavailable') from None
            return {"items": [self._event_record(row) for row in rows],
                    "count": len(rows)}

    def approve_request(self, tenant_id, request_id, *, approver):
        """Approve one requested own-tenant request and start its expiry window."""
        tenant_id = _clean_tenant_id(tenant_id)
        request_id = _clean_request_id(request_id)
        approver = _clean_actor(approver, "approver")
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            row = self._fetch_request_locked(tenant_id, request_id)
            if row is None:
                raise ExportRequestNotFoundError("Export request not found")
            if row['state'] != 'requested':
                raise ExportRequestStateError(
                    "Export request is not awaiting approval")
            if approver == row['requested_by']:
                raise ExportRequestStateError(
                    "Export request must be approved by a different actor")
            expires_at = now + int(row['duration_seconds'])
            if not math.isfinite(expires_at):
                raise ExportRequestError("Export request clock is invalid")
            datasets = self._decode_datasets(row['datasets'])
            try:
                self._db.execute("BEGIN IMMEDIATE")
                self._db.execute(
                    "UPDATE " + REQUESTS_TABLE +
                    " SET state='approved', approved_by=?, approved_at=?,"
                    " expires_at=?"
                    " WHERE tenant_id=? AND request_id=? AND state='requested'",
                    (approver, now, expires_at, tenant_id, request_id))
                self._append_event_locked(
                    tenant_id, request_id, "approved", approver, now,
                    {"datasets": datasets,
                     "duration_seconds": int(row['duration_seconds']),
                     "expires_at": expires_at})
                updated = self._fetch_request_locked(tenant_id, request_id)
                self._db.commit()
            except sqlite3.Error:
                self._rollback_quietly()
                raise ExportRequestStorageError(
                    'Export request storage unavailable') from None
            return self._public_record(updated, now)

    def mark_ready(self, tenant_id, request_id, *, actor):
        """Mark an approved unexpired request ready with manifest planning metadata."""
        tenant_id = _clean_tenant_id(tenant_id)
        request_id = _clean_request_id(request_id)
        actor = _clean_actor(actor, "actor")
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            row = self._fetch_request_locked(tenant_id, request_id)
            if row is None:
                raise ExportRequestNotFoundError("Export request not found")
            current_status = self._status_for_row(row, now)
            if current_status == 'expired':
                raise ExportRequestStateError("Export request has expired")
            if current_status != 'approved':
                raise ExportRequestStateError(
                    "Export request is not approved for readiness")
            datasets = self._decode_datasets(row['datasets'])
            manifest_plan = build_manifest_plan(
                tenant_id, request_id, datasets=datasets,
                requested_at=row['requested_at'],
                approved_at=row['approved_at'],
                expires_at=row['expires_at'], ready_at=now)
            manifest_sha256 = manifest_plan['manifest_sha256']
            try:
                self._db.execute("BEGIN IMMEDIATE")
                self._db.execute(
                    "UPDATE " + REQUESTS_TABLE +
                    " SET state='ready', ready_by=?, ready_at=?,"
                    " manifest_plan=?, manifest_plan_sha256=?"
                    " WHERE tenant_id=? AND request_id=? AND state='approved'",
                    (actor, now, _canonical_json(manifest_plan),
                     manifest_sha256, tenant_id, request_id))
                self._append_event_locked(
                    tenant_id, request_id, "ready", actor, now,
                    {"datasets": datasets,
                     "manifest_plan_format": MANIFEST_PLAN_FORMAT,
                     "manifest_plan_version": MANIFEST_PLAN_VERSION,
                     "manifest_plan_sha256": manifest_sha256,
                     "actual_export_performed": False,
                     "files_generated": False})
                updated = self._fetch_request_locked(tenant_id, request_id)
                self._db.commit()
            except sqlite3.Error:
                self._rollback_quietly()
                raise ExportRequestStorageError(
                    'Export request storage unavailable') from None
            return self._public_record(updated, now)

    def cancel_request(self, tenant_id, request_id, *, actor):
        """Cancel an unexpired own-tenant request; repeat cancel is idempotent."""
        tenant_id = _clean_tenant_id(tenant_id)
        request_id = _clean_request_id(request_id)
        actor = _clean_actor(actor, "actor")
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            row = self._fetch_request_locked(tenant_id, request_id)
            if row is None:
                raise ExportRequestNotFoundError("Export request not found")
            current_status = self._status_for_row(row, now)
            if current_status == 'cancelled':
                return self._public_record(row, now)
            if current_status == 'expired':
                raise ExportRequestStateError("Export request has expired")
            datasets = self._decode_datasets(row['datasets'])
            try:
                self._db.execute("BEGIN IMMEDIATE")
                self._db.execute(
                    "UPDATE " + REQUESTS_TABLE +
                    " SET state='cancelled', cancelled_by=?, cancelled_at=?"
                    " WHERE tenant_id=? AND request_id=? AND state=?",
                    (actor, now, tenant_id, request_id, row['state']))
                self._append_event_locked(
                    tenant_id, request_id, "cancelled", actor, now,
                    {"datasets": datasets,
                     "previous_status": current_status,
                     "previous_manifest_plan_sha256":
                         row['manifest_plan_sha256']})
                updated = self._fetch_request_locked(tenant_id, request_id)
                self._db.commit()
            except sqlite3.Error:
                self._rollback_quietly()
                raise ExportRequestStorageError(
                    'Export request storage unavailable') from None
            return self._public_record(updated, now)


__all__ = [
    "CHECKSUM_ALGORITHM",
    "DEFAULT_QUERY_LIMIT",
    "EVENTS_TABLE",
    "EVENT_ACTIONS",
    "EXPORT_DATASETS",
    "ExportRequestError",
    "ExportRequestNotFoundError",
    "ExportRequestStateError",
    "ExportRequestStorageError",
    "ExportRequestValidationError",
    "LIFECYCLE_STATES",
    "MANIFEST_PLAN_FORMAT",
    "MANIFEST_PLAN_VERSION",
    "MAX_QUERY_LIMIT",
    "MAX_QUERY_OFFSET",
    "MAX_REQUEST_DURATION_SECONDS",
    "PilotExportRequestRegistry",
    "RAW_STATES",
    "REQUESTS_TABLE",
    "REQUEST_ID_PATTERN",
    "build_manifest_plan",
]

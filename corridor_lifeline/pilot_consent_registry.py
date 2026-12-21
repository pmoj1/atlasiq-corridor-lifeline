"""Tenant-scoped pilot consent acknowledgement registry backend (A335).

Audit of existing code before adding this module (2026-12-21):
- ``pilot.py`` has a demo task state tuple ``new/acknowledged/resolved`` for
  roadmap tasks, not consent/document acknowledgement records.
- ``pilot_incidents.py`` (A321) has incident acknowledgement/escalation timers
  and notes, not consent document versions, actor-role acknowledgements,
  superseded-version detection or withdrawal records.
- ``pilot_support_access.py`` (A324) stores support-access grants with
  approve/deny/revoke state, not consent document acknowledgements.
- ``pilot_document_store.py`` stores uploaded document payloads with hashes,
  not consent document type/version acknowledgement or withdrawal state.
- ``tenant_audit.py``/``tenant_auth.py``/``pilot_data.py`` provide audit
  chains and audit rows, not a tenant-scoped consent acknowledgement registry.
No existing consent/acknowledgement registry capability was found, so A335
adds ONE new standalone stdlib-only module and tests without editing
``mining_server.py`` or any other lane's file.

Public contract:
- ``PilotConsentRegistry(path, *, now=None)`` (aliases ``PilotConsentStore``
  and ``ConsentRegistry``) stores tenant-scoped consent documents,
  immutable acknowledgements, immutable withdrawal records and append-only
  document-version history in private SQLite via ``prepare_private_sqlite``
  (0600 file / 0700 directory; ``:memory:`` supported; context manager;
  idempotent close). Callers may choose an isolated test path or the existing
  private ``pilot.sqlite3`` path for future coordinated wiring so existing
  backup/restore snapshots include the consent tables without adding a
  database file. Every read/write query is scoped by caller-supplied
  ``tenant_id``; same document types/versions/acknowledgement ids/withdrawal
  ids are independent across tenants; foreign and missing ids are
  indistinguishable.
- Document registry: ``register_document(tenant_id, document_type, version,
  *, actor_role, actor_id, at=None)`` validates clean tenant/document/version/
  role/actor, sets the current version for one tenant's document type (same
  version is an idempotent no-op returning ``version_changed: false``) and
  appends an immutable version-history event when the version changes;
  ``get_document``/``list_documents``/``list_document_versions`` are
  tenant-scoped.
- Acknowledgements: ``acknowledge(tenant_id, document_type, document_version,
  actor_role, actor_id, *, acknowledgement_id=None, at=None,
  allow_superseded=False)`` records an immutable acknowledgement for a
  registered document type with ``acknowledged_at`` from the injected clock
  (or explicit ``at``), actor role/id and acknowledgement id (generated
  ``ack_...`` or caller-supplied safe id). A version different from the
  tenant's current document version is rejected with
  ``ConsentSupersededVersionError`` unless ``allow_superseded=True`` records
  the historical acknowledgement as superseded. Public acknowledgement records
  include computed ``status`` in ``active``/``superseded``/``withdrawn``,
  ``active``, ``superseded``, ``superseded_by_version``, ``current_version``
  and withdrawal metadata from the immutable withdrawal record.
- Superseded-version detection: changing a tenant document type's current
  version makes prior non-withdrawn acknowledgements for older versions report
  ``superseded``; ``detect_superseded(tenant_id, *, document_type=None)``
  (alias ``superseded_acknowledgements``) returns own-tenant superseded
  acknowledgements only; ``list_acknowledgements`` can filter by document type,
  version, actor id or computed status. Version comparisons are exact
  equality of caller-supplied version tokens (no implicit semantic ordering).
- Withdrawal/revocation: ``withdraw_acknowledgement(tenant_id,
  acknowledgement_id, *, actor_role, actor_id, reason=None, at=None,
  withdrawal_id=None)`` records an immutable withdrawal for one own-tenant
  acknowledgement (one withdrawal per acknowledgement; repeat returns the
  existing record with ``changed: false`` and creates nothing), returns
  ``{acknowledgement, withdrawal, changed}``; ``get_withdrawal`` and
  ``list_withdrawals`` expose own-tenant immutable withdrawal records; foreign/
  missing acknowledgement ids raise generic ``ConsentNotFound``.
- Audit-ready records and safety: acknowledgement/withdrawal/version-history
  tables have SQLite triggers aborting UPDATE/DELETE; public records carry
  stable ids, normalized UTC microseconds timestamps, actor role/id,
  document/version and computed state; no secret values are accepted in actor/
  reason/document fields or persisted; all validation errors are static
  messages that never echo raw secret-like values. No actual signing,
  cryptographic signing claim, network, email, provider or deployment action
  is performed. Synthetic tests only. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

CONSENT_FORMAT = 'atlasiq-pilot-consent-registry'
CONSENT_VERSION = 1
ACK_STATUSES = ('active', 'superseded', 'withdrawn')
ACTOR_ROLES = ('admin', 'member')
MAX_TENANT_ID_LENGTH = 200
MAX_DOCUMENT_TYPE_LENGTH = 64
MAX_VERSION_LENGTH = 64
MAX_ACTOR_ID_LENGTH = 200
MAX_REASON_LENGTH = 500
MAX_RECORD_ID_LENGTH = 128
DEFAULT_LIST_LIMIT = 100
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
_DOCUMENT_TYPE = re.compile(r'^[a-z][a-z0-9_.-]{0,63}$')
_VERSION = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$')
_RECORD_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pilot_consent_documents (
    tenant_id TEXT NOT NULL,
    document_type TEXT NOT NULL,
    current_version TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by_role TEXT NOT NULL,
    updated_by_id TEXT NOT NULL,
    PRIMARY KEY(tenant_id, document_type)
);
CREATE TABLE IF NOT EXISTS pilot_consent_document_versions (
    tenant_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    document_type TEXT NOT NULL,
    version TEXT NOT NULL,
    registered_at TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    PRIMARY KEY(tenant_id, version_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_consent_versions_tenant_doc
    ON pilot_consent_document_versions(tenant_id, document_type, registered_at);
CREATE TABLE IF NOT EXISTS pilot_consent_acknowledgements (
    tenant_id TEXT NOT NULL,
    acknowledgement_id TEXT NOT NULL,
    document_type TEXT NOT NULL,
    document_version TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    acknowledged_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, acknowledgement_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_consent_ack_tenant_doc
    ON pilot_consent_acknowledgements(
        tenant_id, document_type, document_version, acknowledged_at);
CREATE TABLE IF NOT EXISTS pilot_consent_withdrawals (
    tenant_id TEXT NOT NULL,
    withdrawal_id TEXT NOT NULL,
    acknowledgement_id TEXT NOT NULL,
    withdrawn_at TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    reason TEXT,
    PRIMARY KEY(tenant_id, withdrawal_id),
    UNIQUE(tenant_id, acknowledgement_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_consent_withdrawals_tenant_ack
    ON pilot_consent_withdrawals(tenant_id, acknowledgement_id, withdrawn_at);
CREATE TRIGGER IF NOT EXISTS trg_pilot_consent_versions_no_update
    BEFORE UPDATE ON pilot_consent_document_versions
    BEGIN SELECT RAISE(ABORT, 'pilot consent version history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_consent_versions_no_delete
    BEFORE DELETE ON pilot_consent_document_versions
    BEGIN SELECT RAISE(ABORT, 'pilot consent version history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_consent_ack_no_update
    BEFORE UPDATE ON pilot_consent_acknowledgements
    BEGIN SELECT RAISE(ABORT, 'pilot consent acknowledgements are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_consent_ack_no_delete
    BEFORE DELETE ON pilot_consent_acknowledgements
    BEGIN SELECT RAISE(ABORT, 'pilot consent acknowledgements are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_consent_withdrawals_no_update
    BEFORE UPDATE ON pilot_consent_withdrawals
    BEGIN SELECT RAISE(ABORT, 'pilot consent withdrawals are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_consent_withdrawals_no_delete
    BEFORE DELETE ON pilot_consent_withdrawals
    BEGIN SELECT RAISE(ABORT, 'pilot consent withdrawals are immutable'); END;
"""


class ConsentRegistryError(ValueError):
    """Base safe error for consent registry operations."""


class ConsentValidationError(ConsentRegistryError):
    """Invalid consent input, role, version, timestamp, id or clock."""


class ConsentNotFound(ConsentRegistryError):
    """Own-tenant document/acknowledgement/withdrawal was not found."""


class ConsentConflict(ConsentRegistryError):
    """An acknowledgement or withdrawal id already exists for this tenant."""


class ConsentSupersededVersionError(ConsentRegistryError):
    """Acknowledgement targets a document version that is not current."""


def _clean_tenant_id(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id:
        raise ConsentValidationError('tenant_id is required')
    if (len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise ConsentValidationError('tenant_id is invalid')
    return tenant_id


def _clean_document_type(document_type):
    if (not isinstance(document_type, str)
            or len(document_type) > MAX_DOCUMENT_TYPE_LENGTH
            or _DOCUMENT_TYPE.fullmatch(document_type) is None):
        raise ConsentValidationError('document_type is invalid')
    return document_type


def _clean_version(document_version):
    if (not isinstance(document_version, str)
            or len(document_version) > MAX_VERSION_LENGTH
            or _VERSION.fullmatch(document_version) is None):
        raise ConsentValidationError('document_version is invalid')
    return document_version


def _clean_role(actor_role):
    if not isinstance(actor_role, str) or actor_role not in ACTOR_ROLES:
        raise ConsentValidationError(
            'actor_role must be one of: ' + ', '.join(ACTOR_ROLES))
    return actor_role


def _clean_actor_id(actor_id):
    if not isinstance(actor_id, str) or not actor_id:
        raise ConsentValidationError('actor_id is required')
    if (len(actor_id) > MAX_ACTOR_ID_LENGTH
            or actor_id != actor_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in actor_id)):
        raise ConsentValidationError('actor_id is invalid')
    if _SECRET_TEXT.search(actor_id):
        raise ConsentValidationError(
            'actor_id must not contain secret-like values')
    return actor_id


def _clean_record_id(value, label, prefix):
    if value is None:
        return prefix + secrets.token_hex(12)
    return _clean_required_record_id(value, label)


def _clean_required_record_id(value, label):
    if (not isinstance(value, str) or len(value) > MAX_RECORD_ID_LENGTH
            or _RECORD_ID.fullmatch(value) is None):
        raise ConsentValidationError(f'{label} is invalid')
    return value


def _clean_reason(reason):
    if reason is None:
        return None
    if not isinstance(reason, str):
        raise ConsentValidationError('reason must be text or None')
    if not reason or len(reason) > MAX_REASON_LENGTH:
        raise ConsentValidationError(
            f'reason must be 1-{MAX_REASON_LENGTH} characters')
    if reason != reason.strip():
        raise ConsentValidationError(
            'reason must not have leading or trailing whitespace')
    if any(ord(char) < 32 or ord(char) == 127 for char in reason):
        raise ConsentValidationError('reason contains control characters')
    if _SECRET_TEXT.search(reason):
        raise ConsentValidationError(
            'reason must not contain secret-like values')
    return reason


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise ConsentValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise ConsentValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise ConsentValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise ConsentValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise ConsentValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    else:
        raise ConsentValidationError(
            f'{label} must be a timezone-aware timestamp')
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError
        return parsed.astimezone(timezone.utc).isoformat(
            timespec='microseconds')
    except (ValueError, OverflowError):
        raise ConsentValidationError(
            f'{label} must be a timezone-aware timestamp') from None


def _row_to_document(row):
    return {
        'tenant_id': row['tenant_id'],
        'document_type': row['document_type'],
        'current_version': row['current_version'],
        'updated_at': row['updated_at'],
        'updated_by_role': row['updated_by_role'],
        'updated_by_id': row['updated_by_id'],
    }


def _row_to_withdrawal(row):
    return {
        'withdrawal_id': row['withdrawal_id'],
        'tenant_id': row['tenant_id'],
        'acknowledgement_id': row['acknowledgement_id'],
        'withdrawn_at': row['withdrawn_at'],
        'actor_role': row['actor_role'],
        'actor_id': row['actor_id'],
        'reason': row['reason'],
    }


class PilotConsentRegistry:
    """SQLite-backed tenant-scoped consent acknowledgement registry."""

    def __init__(self, path, *, now=None):
        if now is not None and not callable(now):
            raise ConsentValidationError('now must be callable')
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
            raise ConsentRegistryError('Consent registry is closed')

    def _clock_now(self):
        try:
            value = self._now()
        except Exception:
            raise ConsentRegistryError('Consent clock is invalid') from None
        try:
            return _coerce_instant(value, 'clock')
        except ConsentValidationError:
            raise ConsentRegistryError('Consent clock is invalid') from None

    def _resolve_at(self, at):
        if at is None:
            return self._clock_now()
        return _coerce_instant(at, 'at')

    def register_document(self, tenant_id, document_type, version, *,
                          actor_role, actor_id, at=None):
        """Register/set the current document version for one tenant document."""
        tenant_id = _clean_tenant_id(tenant_id)
        document_type = _clean_document_type(document_type)
        version = _clean_version(version)
        actor_role = _clean_role(actor_role)
        actor_id = _clean_actor_id(actor_id)
        stamp = self._resolve_at(at)
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._db.execute(
                    'SELECT tenant_id, document_type, current_version,'
                    ' updated_at, updated_by_role, updated_by_id'
                    ' FROM pilot_consent_documents'
                    ' WHERE tenant_id=? AND document_type=?',
                    (tenant_id, document_type)).fetchone()
                if existing is not None and existing['current_version'] == version:
                    self._db.rollback()
                    public = _row_to_document(existing)
                    public.update(previous_version=version, version_changed=False,
                                  version_id=None)
                    return public
                previous = (existing['current_version']
                            if existing is not None else None)
                version_id = 'ver_' + secrets.token_hex(12)
                if existing is None:
                    self._db.execute(
                        'INSERT INTO pilot_consent_documents'
                        '(tenant_id, document_type, current_version, updated_at,'
                        ' updated_by_role, updated_by_id) VALUES(?,?,?,?,?,?)',
                        (tenant_id, document_type, version, stamp, actor_role,
                         actor_id))
                else:
                    self._db.execute(
                        'UPDATE pilot_consent_documents SET current_version=?,'
                        ' updated_at=?, updated_by_role=?, updated_by_id=?'
                        ' WHERE tenant_id=? AND document_type=?',
                        (version, stamp, actor_role, actor_id, tenant_id,
                         document_type))
                self._db.execute(
                    'INSERT INTO pilot_consent_document_versions'
                    '(tenant_id, version_id, document_type, version,'
                    ' registered_at, actor_role, actor_id) VALUES(?,?,?,?,?,?,?)',
                    (tenant_id, version_id, document_type, version, stamp,
                     actor_role, actor_id))
                self._db.commit()
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        return {
            'tenant_id': tenant_id,
            'document_type': document_type,
            'current_version': version,
            'updated_at': stamp,
            'updated_by_role': actor_role,
            'updated_by_id': actor_id,
            'previous_version': previous,
            'version_changed': True,
            'version_id': version_id,
        }

    set_current_version = register_document

    def get_document(self, tenant_id, document_type):
        tenant_id = _clean_tenant_id(tenant_id)
        document_type = _clean_document_type(document_type)
        with self._lock:
            self._require_open()
            row = self._db.execute(
                'SELECT tenant_id, document_type, current_version, updated_at,'
                ' updated_by_role, updated_by_id FROM pilot_consent_documents'
                ' WHERE tenant_id=? AND document_type=?',
                (tenant_id, document_type)).fetchone()
        return _row_to_document(row) if row is not None else None

    def list_documents(self, tenant_id):
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                'SELECT tenant_id, document_type, current_version, updated_at,'
                ' updated_by_role, updated_by_id FROM pilot_consent_documents'
                ' WHERE tenant_id=? ORDER BY document_type ASC',
                (tenant_id,)).fetchall()
        return [_row_to_document(row) for row in rows]

    def list_document_versions(self, tenant_id, *, document_type=None,
                               limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if document_type is not None:
            document_type = _clean_document_type(document_type)
        _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if document_type is not None:
            clauses.append('document_type=?')
            params.append(document_type)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                'SELECT tenant_id, version_id, document_type, version,'
                ' registered_at, actor_role, actor_id'
                ' FROM pilot_consent_document_versions WHERE '
                + ' AND '.join(clauses)
                + ' ORDER BY registered_at ASC, rowid ASC LIMIT ? OFFSET ?',
                params).fetchall()
        return [{
            'version_id': row['version_id'],
            'tenant_id': row['tenant_id'],
            'document_type': row['document_type'],
            'version': row['version'],
            'registered_at': row['registered_at'],
            'actor_role': row['actor_role'],
            'actor_id': row['actor_id'],
        } for row in rows]

    def _ack_public_locked(self, row):
        withdrawal = self._db.execute(
            'SELECT * FROM pilot_consent_withdrawals'
            ' WHERE tenant_id=? AND acknowledgement_id=?',
            (row['tenant_id'], row['acknowledgement_id'])).fetchone()
        document = self._db.execute(
            'SELECT current_version FROM pilot_consent_documents'
            ' WHERE tenant_id=? AND document_type=?',
            (row['tenant_id'], row['document_type'])).fetchone()
        current_version = (document['current_version']
                           if document is not None else None)
        withdrawal_public = (None if withdrawal is None
                             else _row_to_withdrawal(withdrawal))
        withdrawn = withdrawal_public is not None
        superseded = (current_version is not None
                      and row['document_version'] != current_version)
        if withdrawn:
            status = 'withdrawn'
        elif superseded:
            status = 'superseded'
        else:
            status = 'active'
        return {
            'acknowledgement_id': row['acknowledgement_id'],
            'tenant_id': row['tenant_id'],
            'document_type': row['document_type'],
            'document_version': row['document_version'],
            'actor_role': row['actor_role'],
            'actor_id': row['actor_id'],
            'acknowledged_at': row['acknowledged_at'],
            'status': status,
            'active': status == 'active',
            'superseded': superseded,
            'superseded_by_version': (current_version if superseded else None),
            'current_version': current_version,
            'withdrawn': withdrawn,
            'withdrawal_id': (withdrawal_public['withdrawal_id']
                              if withdrawal_public else None),
            'withdrawn_at': (withdrawal_public['withdrawn_at']
                             if withdrawal_public else None),
            'withdrawn_by_role': (withdrawal_public['actor_role']
                                  if withdrawal_public else None),
            'withdrawn_by_id': (withdrawal_public['actor_id']
                                if withdrawal_public else None),
            'withdrawal_reason': (withdrawal_public['reason']
                                  if withdrawal_public else None),
        }

    def acknowledge(self, tenant_id, document_type, document_version,
                    actor_role, actor_id, *, acknowledgement_id=None,
                    at=None, allow_superseded=False):
        """Record one immutable own-tenant consent acknowledgement."""
        tenant_id = _clean_tenant_id(tenant_id)
        document_type = _clean_document_type(document_type)
        document_version = _clean_version(document_version)
        actor_role = _clean_role(actor_role)
        actor_id = _clean_actor_id(actor_id)
        if type(allow_superseded) is not bool:
            raise ConsentValidationError('allow_superseded must be a boolean')
        acknowledgement_id = _clean_record_id(
            acknowledgement_id, 'acknowledgement_id', 'ack_')
        stamp = self._resolve_at(at)
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                document = self._db.execute(
                    'SELECT current_version FROM pilot_consent_documents'
                    ' WHERE tenant_id=? AND document_type=?',
                    (tenant_id, document_type)).fetchone()
                if document is None:
                    self._db.rollback()
                    raise ConsentNotFound(
                        'Document type is not registered for this tenant')
                current_version = document['current_version']
                if (document_version != current_version
                        and not allow_superseded):
                    self._db.rollback()
                    raise ConsentSupersededVersionError(
                        'Document version is not current for this tenant')
                existing = self._db.execute(
                    'SELECT 1 FROM pilot_consent_acknowledgements'
                    ' WHERE tenant_id=? AND acknowledgement_id=?',
                    (tenant_id, acknowledgement_id)).fetchone()
                if existing is not None:
                    self._db.rollback()
                    raise ConsentConflict('Acknowledgement already exists')
                self._db.execute(
                    'INSERT INTO pilot_consent_acknowledgements'
                    '(tenant_id, acknowledgement_id, document_type,'
                    ' document_version, actor_role, actor_id, acknowledged_at)'
                    ' VALUES(?,?,?,?,?,?,?)',
                    (tenant_id, acknowledgement_id, document_type,
                     document_version, actor_role, actor_id, stamp))
                row = self._db.execute(
                    'SELECT * FROM pilot_consent_acknowledgements'
                    ' WHERE tenant_id=? AND acknowledgement_id=?',
                    (tenant_id, acknowledgement_id)).fetchone()
                self._db.commit()
            except (ConsentNotFound, ConsentConflict,
                    ConsentSupersededVersionError):
                raise
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        return self._ack_public_locked(row)

    def get_acknowledgement(self, tenant_id, acknowledgement_id):
        tenant_id = _clean_tenant_id(tenant_id)
        acknowledgement_id = _clean_required_record_id(
            acknowledgement_id, 'acknowledgement_id')
        with self._lock:
            self._require_open()
            row = self._db.execute(
                'SELECT * FROM pilot_consent_acknowledgements'
                ' WHERE tenant_id=? AND acknowledgement_id=?',
                (tenant_id, acknowledgement_id)).fetchone()
            if row is None:
                return None
            return self._ack_public_locked(row)

    def list_acknowledgements(self, tenant_id, *, document_type=None,
                              document_version=None, actor_id=None,
                              status=None, limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if document_type is not None:
            document_type = _clean_document_type(document_type)
        if document_version is not None:
            document_version = _clean_version(document_version)
        if actor_id is not None:
            actor_id = _clean_actor_id(actor_id)
        if status is not None and status not in ACK_STATUSES:
            raise ConsentValidationError(
                'status must be one of: ' + ', '.join(ACK_STATUSES))
        _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if document_type is not None:
            clauses.append('document_type=?')
            params.append(document_type)
        if document_version is not None:
            clauses.append('document_version=?')
            params.append(document_version)
        if actor_id is not None:
            clauses.append('actor_id=?')
            params.append(actor_id)
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                'SELECT * FROM pilot_consent_acknowledgements WHERE '
                + ' AND '.join(clauses)
                + ' ORDER BY acknowledged_at ASC, rowid ASC',
                params).fetchall()
            records = [self._ack_public_locked(row) for row in rows]
        if status is not None:
            records = [item for item in records if item['status'] == status]
        return records[offset:offset + limit]

    def detect_superseded(self, tenant_id, *, document_type=None):
        """Return own-tenant non-withdrawn acknowledgements on old versions."""
        return self.list_acknowledgements(
            tenant_id, document_type=document_type, status='superseded',
            limit=MAX_LIST_LIMIT, offset=0)

    superseded_acknowledgements = detect_superseded

    def withdraw_acknowledgement(self, tenant_id, acknowledgement_id, *,
                                 actor_role, actor_id, reason=None, at=None,
                                 withdrawal_id=None):
        """Record one immutable withdrawal for an own-tenant acknowledgement."""
        tenant_id = _clean_tenant_id(tenant_id)
        acknowledgement_id = _clean_required_record_id(
            acknowledgement_id, 'acknowledgement_id')
        actor_role = _clean_role(actor_role)
        actor_id = _clean_actor_id(actor_id)
        reason = _clean_reason(reason)
        withdrawal_id = _clean_record_id(
            withdrawal_id, 'withdrawal_id', 'wd_')
        stamp = self._resolve_at(at)
        with self._lock:
            self._require_open()
            try:
                self._db.execute('BEGIN IMMEDIATE')
                ack_row = self._db.execute(
                    'SELECT * FROM pilot_consent_acknowledgements'
                    ' WHERE tenant_id=? AND acknowledgement_id=?',
                    (tenant_id, acknowledgement_id)).fetchone()
                if ack_row is None:
                    self._db.rollback()
                    raise ConsentNotFound('Acknowledgement not found')
                existing = self._db.execute(
                    'SELECT * FROM pilot_consent_withdrawals'
                    ' WHERE tenant_id=? AND acknowledgement_id=?',
                    (tenant_id, acknowledgement_id)).fetchone()
                if existing is not None:
                    self._db.rollback()
                    return {
                        'acknowledgement': self._ack_public_locked(ack_row),
                        'withdrawal': _row_to_withdrawal(existing),
                        'changed': False,
                    }
                id_clash = self._db.execute(
                    'SELECT 1 FROM pilot_consent_withdrawals'
                    ' WHERE tenant_id=? AND withdrawal_id=?',
                    (tenant_id, withdrawal_id)).fetchone()
                if id_clash is not None:
                    self._db.rollback()
                    raise ConsentConflict('Withdrawal already exists')
                self._db.execute(
                    'INSERT INTO pilot_consent_withdrawals'
                    '(tenant_id, withdrawal_id, acknowledgement_id,'
                    ' withdrawn_at, actor_role, actor_id, reason)'
                    ' VALUES(?,?,?,?,?,?,?)',
                    (tenant_id, withdrawal_id, acknowledgement_id, stamp,
                     actor_role, actor_id, reason))
                withdrawal_row = self._db.execute(
                    'SELECT * FROM pilot_consent_withdrawals'
                    ' WHERE tenant_id=? AND withdrawal_id=?',
                    (tenant_id, withdrawal_id)).fetchone()
                self._db.commit()
            except (ConsentNotFound, ConsentConflict):
                raise
            except Exception:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                raise
        with self._lock:
            ack_public = self._ack_public_locked(ack_row)
        return {
            'acknowledgement': ack_public,
            'withdrawal': _row_to_withdrawal(withdrawal_row),
            'changed': True,
        }

    revoke_acknowledgement = withdraw_acknowledgement

    def get_withdrawal(self, tenant_id, withdrawal_id):
        tenant_id = _clean_tenant_id(tenant_id)
        withdrawal_id = _clean_required_record_id(
            withdrawal_id, 'withdrawal_id')
        with self._lock:
            self._require_open()
            row = self._db.execute(
                'SELECT * FROM pilot_consent_withdrawals'
                ' WHERE tenant_id=? AND withdrawal_id=?',
                (tenant_id, withdrawal_id)).fetchone()
        return _row_to_withdrawal(row) if row is not None else None

    def list_withdrawals(self, tenant_id, *, acknowledgement_id=None,
                         limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if acknowledgement_id is not None:
            acknowledgement_id = _clean_record_id(
                acknowledgement_id, 'acknowledgement_id', 'ack_')
        _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if acknowledgement_id is not None:
            clauses.append('acknowledgement_id=?')
            params.append(acknowledgement_id)
        params.extend([limit, offset])
        with self._lock:
            self._require_open()
            rows = self._db.execute(
                'SELECT * FROM pilot_consent_withdrawals WHERE '
                + ' AND '.join(clauses)
                + ' ORDER BY withdrawn_at ASC, rowid ASC'
                ' LIMIT ? OFFSET ?', params).fetchall()
        return [_row_to_withdrawal(row) for row in rows]


PilotConsentStore = PilotConsentRegistry
ConsentRegistry = PilotConsentRegistry

__all__ = [
    'CONSENT_FORMAT',
    'CONSENT_VERSION',
    'ACK_STATUSES',
    'ACTOR_ROLES',
    'MAX_TENANT_ID_LENGTH',
    'MAX_DOCUMENT_TYPE_LENGTH',
    'MAX_VERSION_LENGTH',
    'MAX_ACTOR_ID_LENGTH',
    'MAX_REASON_LENGTH',
    'MAX_RECORD_ID_LENGTH',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ConsentRegistryError',
    'ConsentValidationError',
    'ConsentNotFound',
    'ConsentConflict',
    'ConsentSupersededVersionError',
    'PilotConsentRegistry',
    'PilotConsentStore',
    'ConsentRegistry',
]

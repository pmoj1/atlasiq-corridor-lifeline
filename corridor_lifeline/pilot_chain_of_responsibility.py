"""Tenant-scoped pilot chain-of-responsibility party registry backend (A391, stdlib only).

Audit of neighbouring pilot registries before adding this module (2026-12-22):
- ``pilot_consignments.py`` (A384) stores consignment/load records with origin/
  destination/cargo/carrier/vehicle labels, mass/volume, due times and
  booked/in-transit/delivered/cancelled lifecycle; it has no chain-of-
  responsibility party records, party role allowlist (consignor/carrier/driver/
  loader/receiver/scheduler), responsibility statement label, acknowledgement
  pending->acknowledged->revoked lifecycle or party audit history.
- ``pilot_driver_registry.py`` (A363) and ``pilot_vehicle_registry.py`` (A358)
  store synthetic driver/licence and vehicle/registration metadata; neither
  stores responsibility statements, party roles or acknowledgement lifecycles.
- ``pilot_inspections.py`` (A367) stores asset inspection due/completed dates
  and results; ``pilot_permits.py`` (A373) stores label-only permit records and
  expiry listings; ``pilot_shift_handovers.py`` (A382) stores operator shift
  handover narratives/acknowledgement; none is a chain-of-responsibility party
  responsibility statement registry. Existing modules are audited, not edited
  or duplicated.

Honesty boundary (labels only; no legal advice): every record is synthetic
caller-supplied label metadata. It is NOT legal advice, NOT a contract and NOT
a legally binding allocation of responsibility or evidence of a real party,
authority or obligation. Every public record carries ``labels_only=True``,
``legal_advice=False``, ``legally_binding=False``, the fixed
``statement_only_notice`` and ``external_calls=0``. No secrets, personal
contact fields (email/phone/address), customer data, prices or free-text notes
are stored. No network, email, provider, deployment or external call occurs.
Synthetic temp SQLite fixtures only; **NOT YET READY FOR PILOTS** retained.

Public contract:
- Constants: ``PARTY_RECORD_ID_PREFIX='crp_'``,
  ``PARTY_RECORD_ID_PATTERN=r'^crp_[0-9a-f]{24}$'``,
  ``PARTY_ROLES=('consignor','carrier','driver','loader','receiver','scheduler')``,
  ``STATUSES=('pending','acknowledged','revoked')``,
  ``LEGAL_TRANSITIONS={'pending':('acknowledged',),
  'acknowledged':('revoked',),'revoked':()}``,
  ``EVENT_ACTIONS=('created','acknowledged','revoked')``.
- ``PilotChainOfResponsibilityRegistry(path, *, now=None, id_generator=None,
  max_records_per_tenant=500)`` (aliases
  ``PilotChainOfResponsibilityStore``/``ChainOfResponsibilityRegistry``/
  ``ChainOfResponsibilityStore``) persists private SQLite tables
  ``pilot_chain_of_responsibility_records`` and append-only
  ``pilot_chain_of_responsibility_events`` via ``prepare_private_sqlite``
  (0600 file / 0700 directory; ``:memory:``; context manager; idempotent close;
  blank/invalid/directory/symlink paths rejected; closed/invalid storage raises
  fixed 503 error). Callers may pass the existing private ``pilot.sqlite3``
  path for future coordinated wiring without a new database file. Record ids
  default ``crp_<24 lowercase hex>`` or optional callable ``id_generator(prefix)``
  with bounded collision retry; identity is scoped by
  ``(tenant_id, party_record_id)`` and same ids/labels may exist independently
  in another tenant.
- ``create_record(tenant_id, *, party_label, party_role,
  responsibility_statement_label, actor=None, at=None)`` validates clean
  bounded secret/PII-free labels (party <=160 chars; responsibility statement
  <=240 chars), allowlisted ``party_role``, actor (default ``system``;
  secret-like actor stored ``[REDACTED]``), injected clock/explicit aware ``at``,
  and rejects unsupported extra fields. Creates a ``pending`` revision-1 record
  and appends a ``created`` history event atomically; per-tenant total cap is
  enforced transactionally; failures write neither record nor event.
- Acknowledgement lifecycle is strict ``pending -> acknowledged -> revoked``:
  ``acknowledge_record(tenant_id, party_record_id, *, actor=None, at=None)``
  (aliases ``acknowledge_party``/``acknowledge``) accepts only pending records,
  records acknowledged_by/at, increments revision, updates updated_by/at and
  appends ``acknowledged``; already acknowledged/revoked records raise fixed
  state errors. ``revoke_record(tenant_id, party_record_id, *, actor=None,
  reason=None, at=None)`` (aliases ``revoke_party``/``revoke``) accepts only
  acknowledged records, validates optional bounded secret-free ``reason``,
  records revoked_by/at/reason, increments revision and appends ``revoked``;
  pending or already-revoked records raise fixed state errors. Missing/foreign
  ids raise generic ``PartyRecordNotFoundError('Party responsibility record
  not found')`` with no mutation/events; all failures roll back atomically.
- Read-only ``get_record(tenant_id, party_record_id)`` returns own-tenant
  public metadata or ``None`` for missing/foreign. ``list_records(tenant_id, *,
  status=None, party_role=None, party_label=None, limit=200, offset=0)``
  returns own-tenant records ordered ``(party_key ASC, party_record_id ASC)``
  with validated status/role/label filters and strict bounded pagination.
  ``list_history(tenant_id, party_record_id=None, *, action=None, limit=200,
  offset=0)`` (aliases ``list_events``/``list_audit``) and
  ``get_history(tenant_id, party_record_id, *, action=None, limit=200,
  offset=0)`` return chronological append-only events with
  ``event_id, tenant_id, party_record_id, action, actor, at, detail``.
  SQLite triggers retain records (no DELETE), protect immutable identity/label/
  role/creator/created fields and increasing revision, enforce legal status
  transitions and acknowledgement/revocation metadata, reject updates to
  revoked records and reject event UPDATE/DELETE.
- All validation/secret/not-found/state/transition/limit/storage errors are
  fixed secret-free messages with status/code attributes and never echo raw
  inputs, labels, ids, reasons or paths.
"""
from __future__ import annotations

from datetime import datetime, timezone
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

PARTY_RECORDS_TABLE = 'pilot_chain_of_responsibility_records'
PARTY_EVENTS_TABLE = 'pilot_chain_of_responsibility_events'
PARTY_RECORD_ID_PREFIX = 'crp_'
PARTY_RECORD_ID_PATTERN = r'^crp_[0-9a-f]{24}$'
_PARTY_RECORD_ID_RE = re.compile(PARTY_RECORD_ID_PATTERN)
PARTY_ROLES = ('consignor', 'carrier', 'driver', 'loader', 'receiver',
               'scheduler')
STATUSES = ('pending', 'acknowledged', 'revoked')
LEGAL_TRANSITIONS = {
    'pending': ('acknowledged',),
    'acknowledged': ('revoked',),
    'revoked': (),
}
EVENT_ACTIONS = ('created', 'acknowledged', 'revoked')
STATEMENT_ONLY_NOTICE = (
    'Synthetic chain-of-responsibility party label record only; not legal '
    'advice, not a contract, not a legally binding allocation of '
    'responsibility and not evidence of a real party, authority or obligation.'
)
DEFAULT_MAX_RECORDS_PER_TENANT = 500
HARD_MAX_RECORDS_PER_TENANT = 1000
MAX_TENANT_ID_LENGTH = 200
MAX_ID_LENGTH = 64
MAX_LABEL_CHARS = 160
MAX_STATEMENT_CHARS = 240
MAX_ACTOR_CHARS = 254
MAX_REASON_CHARS = 500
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
    r'|pbkdf2_sha256\$[0-9]+\$'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+'
    r')')
_PII_TEXT = re.compile(
    r'(?i)\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b')
_PHONE_CANDIDATE = re.compile(r'(?<!\d)\+?\d[\d().\-\s]{7,}\d(?!\d)')


def _has_pii(value):
    if _PII_TEXT.search(value):
        return True
    return any(
        sum(char.isdigit() for char in match.group(0)) >= 10
        for match in _PHONE_CANDIDATE.finditer(value))

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {PARTY_RECORDS_TABLE} (
    tenant_id TEXT NOT NULL,
    party_record_id TEXT NOT NULL,
    party_label TEXT NOT NULL,
    party_key TEXT NOT NULL,
    party_role TEXT NOT NULL CHECK(party_role IN (
        'consignor','carrier','driver','loader','receiver','scheduler')),
    responsibility_statement_label TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN (
        'pending','acknowledged','revoked')),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    acknowledged_by TEXT,
    acknowledged_at TEXT,
    revoked_by TEXT,
    revoked_at TEXT,
    revocation_reason TEXT,
    PRIMARY KEY(tenant_id, party_record_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_chain_resp_tenant_party
    ON {PARTY_RECORDS_TABLE}(tenant_id, party_key, party_record_id);
CREATE TABLE IF NOT EXISTS {PARTY_EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    party_record_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'created','acknowledged','revoked')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_chain_resp_events_tenant
    ON {PARTY_EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_chain_resp_no_delete
    BEFORE DELETE ON {PARTY_RECORDS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot chain responsibility records are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_chain_resp_immutable
    BEFORE UPDATE ON {PARTY_RECORDS_TABLE}
    WHEN NEW.tenant_id IS NOT OLD.tenant_id
      OR NEW.party_record_id IS NOT OLD.party_record_id
      OR NEW.party_label IS NOT OLD.party_label
      OR NEW.party_key IS NOT OLD.party_key
      OR NEW.party_role IS NOT OLD.party_role
      OR NEW.responsibility_statement_label IS NOT OLD.responsibility_statement_label
      OR NEW.created_by IS NOT OLD.created_by
      OR NEW.created_at IS NOT OLD.created_at
      OR NEW.revision <= OLD.revision
    BEGIN SELECT RAISE(ABORT, 'pilot chain responsibility immutable fields are protected'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_chain_resp_revoked_terminal
    BEFORE UPDATE ON {PARTY_RECORDS_TABLE}
    WHEN OLD.status = 'revoked'
    BEGIN SELECT RAISE(ABORT, 'pilot chain responsibility record is revoked and immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_chain_resp_status_transition
    BEFORE UPDATE OF status ON {PARTY_RECORDS_TABLE}
    WHEN NEW.status IS NOT OLD.status
      AND NOT (
        (OLD.status = 'pending' AND NEW.status = 'acknowledged')
        OR (OLD.status = 'acknowledged' AND NEW.status = 'revoked')
      )
    BEGIN SELECT RAISE(ABORT, 'pilot chain responsibility invalid status transition'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_chain_resp_ack_metadata
    BEFORE UPDATE ON {PARTY_RECORDS_TABLE}
    WHEN (NEW.status = 'acknowledged' AND OLD.status = 'pending' AND (
            NEW.acknowledged_by IS NULL OR NEW.acknowledged_at IS NULL
            OR NEW.revoked_by IS NOT OLD.revoked_by
            OR NEW.revoked_at IS NOT OLD.revoked_at
            OR NEW.revocation_reason IS NOT OLD.revocation_reason))
      OR (NEW.status = 'revoked' AND OLD.status = 'acknowledged' AND (
            NEW.revoked_by IS NULL OR NEW.revoked_at IS NULL))
      OR (NEW.status = OLD.status AND (
            NEW.acknowledged_by IS NOT OLD.acknowledged_by
            OR NEW.acknowledged_at IS NOT OLD.acknowledged_at
            OR NEW.revoked_by IS NOT OLD.revoked_by
            OR NEW.revoked_at IS NOT OLD.revoked_at
            OR NEW.revocation_reason IS NOT OLD.revocation_reason))
    BEGIN SELECT RAISE(ABORT, 'pilot chain responsibility lifecycle metadata is invalid'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_chain_resp_ack_immutable
    BEFORE UPDATE ON {PARTY_RECORDS_TABLE}
    WHEN OLD.status IN ('acknowledged','revoked')
      AND (NEW.acknowledged_by IS NOT OLD.acknowledged_by
           OR NEW.acknowledged_at IS NOT OLD.acknowledged_at)
    BEGIN SELECT RAISE(ABORT, 'pilot chain responsibility acknowledgement is immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_chain_resp_events_no_update
    BEFORE UPDATE ON {PARTY_EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot chain responsibility events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_chain_resp_events_no_delete
    BEFORE DELETE ON {PARTY_EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot chain responsibility events are append-only'); END;
"""


class ChainOfResponsibilityRegistryError(ValueError):
    """Fixed, secret-free chain-of-responsibility registry error base."""

    status = 400
    code = 'chain_of_responsibility_registry_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class ChainOfResponsibilityValidationError(ChainOfResponsibilityRegistryError):
    status = 422
    code = 'chain_of_responsibility_validation_error'


class ChainOfResponsibilitySecretError(ChainOfResponsibilityValidationError):
    code = 'chain_of_responsibility_secret_error'


class ChainOfResponsibilityNotFoundError(ChainOfResponsibilityRegistryError):
    status = 404
    code = 'chain_of_responsibility_not_found'


class ChainOfResponsibilityStateError(ChainOfResponsibilityRegistryError):
    status = 409
    code = 'chain_of_responsibility_state_error'


class ChainOfResponsibilityTransitionError(ChainOfResponsibilityStateError):
    code = 'chain_of_responsibility_transition_error'


class ChainOfResponsibilityLimitError(ChainOfResponsibilityRegistryError):
    status = 409
    code = 'chain_of_responsibility_limit_reached'


class ChainOfResponsibilityStorageError(ChainOfResponsibilityRegistryError):
    status = 503
    code = 'chain_of_responsibility_storage_unavailable'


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
        raise ChainOfResponsibilityValidationError(
            'A valid tenant_id is required')
    return tenant_id


def _clean_record_id(party_record_id):
    if (not isinstance(party_record_id, str) or not party_record_id
            or len(party_record_id) > MAX_ID_LENGTH
            or party_record_id != party_record_id.strip()
            or _has_control(party_record_id)
            or _PARTY_RECORD_ID_RE.fullmatch(party_record_id) is None):
        raise ChainOfResponsibilityValidationError(
            'Party record id is invalid')
    return party_record_id


def _clean_label(value, label, *, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str) or not value.strip():
        raise ChainOfResponsibilityValidationError(f'{label} is required')
    if not _valid_utf8(value) or _has_control(value):
        raise ChainOfResponsibilityValidationError(f'{label} is invalid')
    cleaned = value.strip()
    if len(cleaned) > max_chars:
        raise ChainOfResponsibilityValidationError(
            f'{label} must be at most {max_chars} characters')
    if _SECRET_TEXT.search(cleaned):
        raise ChainOfResponsibilitySecretError(
            f'{label} must not contain secret-like values')
    if _has_pii(cleaned):
        raise ChainOfResponsibilityValidationError(
            f'{label} must not contain contact or personal data')
    return cleaned


def _label_key(value):
    normalized = unicodedata.normalize('NFKC', value)
    collapsed = ' '.join(normalized.split())
    return collapsed.casefold()


def _clean_party_role(party_role):
    if party_role not in PARTY_ROLES:
        raise ChainOfResponsibilityValidationError(
            'party_role must be one of: ' + ', '.join(PARTY_ROLES))
    return party_role


def _clean_status(status):
    if status not in STATUSES:
        raise ChainOfResponsibilityValidationError(
            'status must be one of: ' + ', '.join(STATUSES))
    return status


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str) or not _valid_utf8(actor):
        raise ChainOfResponsibilityValidationError('Actor is invalid')
    cleaned = actor.strip()
    if (not cleaned or len(cleaned) > MAX_ACTOR_CHARS
            or _has_control(cleaned)):
        raise ChainOfResponsibilityValidationError('Actor is invalid')
    if _SECRET_TEXT.search(cleaned):
        return REDACTED
    return cleaned


def _clean_reason(reason):
    if reason is None:
        return None
    if not isinstance(reason, str) or not _valid_utf8(reason):
        raise ChainOfResponsibilityValidationError('Reason is invalid')
    if _has_control(reason):
        raise ChainOfResponsibilityValidationError('Reason is invalid')
    cleaned = reason.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_REASON_CHARS or _SECRET_TEXT.search(cleaned):
        raise ChainOfResponsibilityValidationError('Reason is invalid')
    if _has_pii(cleaned):
        raise ChainOfResponsibilityValidationError('Reason is invalid')
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise ChainOfResponsibilityValidationError(
            f'limit must be an integer from 1 to {MAX_LIST_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise ChainOfResponsibilityValidationError(
            f'offset must be an integer from 0 to {MAX_LIST_OFFSET}')
    return limit, offset


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise ChainOfResponsibilityValidationError(label)
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise ChainOfResponsibilityValidationError(label) from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(label)
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise ChainOfResponsibilityValidationError(label) from None
    else:
        raise ChainOfResponsibilityValidationError(label)
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(label)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ChainOfResponsibilityValidationError(label) from None


def _iso(instant):
    return instant.isoformat(timespec='microseconds')


class PilotChainOfResponsibilityRegistry:
    """Private SQLite-backed tenant-scoped party responsibility registry."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_records_per_tenant=DEFAULT_MAX_RECORDS_PER_TENANT):
        if (type(max_records_per_tenant) is not int
                or not 1 <= max_records_per_tenant
                <= HARD_MAX_RECORDS_PER_TENANT):
            raise ChainOfResponsibilityValidationError(
                'max_records_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_RECORDS_PER_TENANT}')
        if now is not None and not callable(now):
            raise ChainOfResponsibilityValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise ChainOfResponsibilityValidationError(
                'id_generator must be callable')
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_records_per_tenant = max_records_per_tenant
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
                ':memory:' if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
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
            raise ChainOfResponsibilityStorageError(
                'Chain of responsibility registry storage unavailable'
            ) from None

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
            raise ChainOfResponsibilityStorageError(
                'Chain of responsibility registry storage is closed')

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
            raise ChainOfResponsibilityValidationError(
                'Chain of responsibility registry clock is invalid') from None
        try:
            return _coerce_instant(
                raw, 'Chain of responsibility registry clock is invalid')
        except ChainOfResponsibilityValidationError:
            raise ChainOfResponsibilityValidationError(
                'Chain of responsibility registry clock is invalid') from None

    def _resolve_instant(self, at):
        if at is None:
            return self._clock_instant()
        return _coerce_instant(
            at, 'at must be a timezone-aware timestamp')

    def _new_record_id_locked(self, tenant_id):
        for _attempt in range(ID_ALLOCATION_ATTEMPTS):
            if self._id_generator is None:
                candidate = PARTY_RECORD_ID_PREFIX + secrets.token_hex(12)
            else:
                try:
                    candidate = self._id_generator(PARTY_RECORD_ID_PREFIX)
                except Exception:
                    raise ChainOfResponsibilityValidationError(
                        'Chain of responsibility id generator is invalid'
                    ) from None
                if (not isinstance(candidate, str)
                        or _PARTY_RECORD_ID_RE.fullmatch(candidate) is None):
                    raise ChainOfResponsibilityValidationError(
                        'Chain of responsibility id generator is invalid')
            existing = self._db.execute(
                f'SELECT 1 FROM {PARTY_RECORDS_TABLE}'
                ' WHERE tenant_id=? AND party_record_id=?',
                (tenant_id, candidate)).fetchone()
            if existing is None:
                return candidate
        raise ChainOfResponsibilityStorageError(
            'Could not allocate party record id')

    def _public_record(self, row):
        return {
            'tenant_id': row['tenant_id'],
            'party_record_id': row['party_record_id'],
            'party_label': row['party_label'],
            'party_role': row['party_role'],
            'responsibility_statement_label':
                row['responsibility_statement_label'],
            'status': row['status'],
            'is_pending': row['status'] == 'pending',
            'is_acknowledged': row['status'] == 'acknowledged',
            'is_revoked': row['status'] == 'revoked',
            'revision': row['revision'],
            'created_by': row['created_by'],
            'created_at': row['created_at'],
            'updated_by': row['updated_by'],
            'updated_at': row['updated_at'],
            'acknowledged_by': row['acknowledged_by'],
            'acknowledged_at': row['acknowledged_at'],
            'revoked_by': row['revoked_by'],
            'revoked_at': row['revoked_at'],
            'revocation_reason': row['revocation_reason'],
            'labels_only': True,
            'legal_advice': False,
            'legally_binding': False,
            'statement_only_notice': STATEMENT_ONLY_NOTICE,
            'external_calls': 0,
        }

    @staticmethod
    def _history_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            detail = {}
        return {
            'event_id': row['event_id'],
            'tenant_id': row['tenant_id'],
            'party_record_id': row['party_record_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _fetch_record_locked(self, tenant_id, party_record_id):
        return self._db.execute(
            f'SELECT * FROM {PARTY_RECORDS_TABLE}'
            ' WHERE tenant_id=? AND party_record_id=?',
            (tenant_id, party_record_id)).fetchone()

    def _append_history_locked(self, tenant_id, party_record_id, action,
                               actor, at, detail):
        self._db.execute(
            f'INSERT INTO {PARTY_EVENTS_TABLE}'
            ' (tenant_id, party_record_id, action, actor, at, detail)'
            ' VALUES (?,?,?,?,?,?)',
            (tenant_id, party_record_id, action, actor, at,
             json.dumps(detail, sort_keys=True, separators=(',', ':'),
                        allow_nan=False)))

    def create_record(
            self, tenant_id, *, party_label, party_role,
            responsibility_statement_label, actor=None, at=None, **extra):
        if extra:
            raise ChainOfResponsibilityValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        party_display = _clean_label(party_label, 'Party label')
        party_role = _clean_party_role(party_role)
        statement = _clean_label(
            responsibility_statement_label,
            'Responsibility statement label',
            max_chars=MAX_STATEMENT_CHARS)
        cleaned_actor = _clean_actor(actor)
        instant = self._resolve_instant(at)
        timestamp = _iso(instant)
        party_key = _label_key(party_display)
        self._require_open()
        with self._lock:
            try:
                self._db.execute('BEGIN IMMEDIATE')
                count = self._db.execute(
                    f'SELECT COUNT(*) FROM {PARTY_RECORDS_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()[0]
                if count >= self.max_records_per_tenant:
                    self._rollback_quietly()
                    raise ChainOfResponsibilityLimitError(
                        'Party responsibility record limit reached for this '
                        'tenant')
                record_id = self._new_record_id_locked(tenant_id)
                self._db.execute(
                    f'INSERT INTO {PARTY_RECORDS_TABLE}'
                    ' (tenant_id, party_record_id, party_label, party_key,'
                    ' party_role, responsibility_statement_label, status,'
                    ' revision, created_by, created_at, updated_by,'
                    ' updated_at, acknowledged_by, acknowledged_at,'
                    ' revoked_by, revoked_at, revocation_reason)'
                    ' VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (tenant_id, record_id, party_display, party_key,
                     party_role, statement, 'pending', 1, cleaned_actor,
                     timestamp, cleaned_actor, timestamp, None, None, None,
                     None, None))
                self._append_history_locked(
                    tenant_id, record_id, 'created', cleaned_actor, timestamp,
                    {'party_label': party_display, 'party_role': party_role,
                     'responsibility_statement_label': statement,
                     'status': 'pending', 'revision': 1})
                self._db.commit()
            except ChainOfResponsibilityRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise ChainOfResponsibilityStorageError(
                    'Chain of responsibility registry storage unavailable'
                ) from None
            row = self._fetch_record_locked(tenant_id, record_id)
            if row is None:
                raise ChainOfResponsibilityStorageError(
                    'Chain of responsibility registry storage unavailable')
            return self._public_record(row)

    def get_record(self, tenant_id, party_record_id):
        tenant_id = _clean_tenant_id(tenant_id)
        party_record_id = _clean_record_id(party_record_id)
        self._require_open()
        with self._lock:
            try:
                row = self._fetch_record_locked(tenant_id, party_record_id)
            except sqlite3.Error:
                raise ChainOfResponsibilityStorageError(
                    'Chain of responsibility registry storage unavailable'
                ) from None
        if row is None:
            return None
        return self._public_record(row)

    def list_records(
            self, tenant_id, *, status=None, party_role=None, party_label=None,
            limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status(status)
        if party_role is not None:
            party_role = _clean_party_role(party_role)
        party_key = (_label_key(_clean_label(party_label, 'Party label'))
                     if party_label is not None else None)
        limit, offset = _clean_limit_offset(limit, offset)
        self._require_open()
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if status is not None:
            clauses.append('status=?')
            params.append(status)
        if party_role is not None:
            clauses.append('party_role=?')
            params.append(party_role)
        if party_key is not None:
            clauses.append('party_key=?')
            params.append(party_key)
        query = (f'SELECT * FROM {PARTY_RECORDS_TABLE}'
                 ' WHERE ' + ' AND '.join(clauses) +
                 ' ORDER BY party_key ASC, party_record_id ASC'
                 ' LIMIT ? OFFSET ?')
        params.extend([limit, offset])
        with self._lock:
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise ChainOfResponsibilityStorageError(
                    'Chain of responsibility registry storage unavailable'
                ) from None
        return [self._public_record(row) for row in rows]

    def acknowledge_record(
            self, tenant_id, party_record_id, *, actor=None, at=None, **extra):
        if extra:
            raise ChainOfResponsibilityValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        party_record_id = _clean_record_id(party_record_id)
        cleaned_actor = _clean_actor(actor)
        instant = self._resolve_instant(at)
        timestamp = _iso(instant)
        self._require_open()
        with self._lock:
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_record_locked(tenant_id, party_record_id)
                if row is None:
                    self._rollback_quietly()
                    raise ChainOfResponsibilityNotFoundError(
                        'Party responsibility record not found')
                old_status = row['status']
                if old_status == 'acknowledged':
                    self._rollback_quietly()
                    raise ChainOfResponsibilityStateError(
                        'Party responsibility record is already acknowledged')
                if old_status == 'revoked':
                    self._rollback_quietly()
                    raise ChainOfResponsibilityStateError(
                        'Revoked party responsibility record cannot be '
                        'acknowledged')
                if old_status != 'pending':
                    self._rollback_quietly()
                    raise ChainOfResponsibilityTransitionError(
                        'Party responsibility record status transition is not '
                        'allowed')
                revision = row['revision'] + 1
                self._db.execute(
                    f'UPDATE {PARTY_RECORDS_TABLE} SET status=?, revision=?,'
                    ' updated_by=?, updated_at=?, acknowledged_by=?,'
                    ' acknowledged_at=?'
                    ' WHERE tenant_id=? AND party_record_id=?',
                    ('acknowledged', revision, cleaned_actor, timestamp,
                     cleaned_actor, timestamp, tenant_id, party_record_id))
                self._append_history_locked(
                    tenant_id, party_record_id, 'acknowledged', cleaned_actor,
                    timestamp,
                    {'previous_status': old_status,
                     'status': 'acknowledged', 'revision': revision})
                self._db.commit()
                updated = self._fetch_record_locked(
                    tenant_id, party_record_id)
            except ChainOfResponsibilityRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise ChainOfResponsibilityStorageError(
                    'Chain of responsibility registry storage unavailable'
                ) from None
            if updated is None:
                raise ChainOfResponsibilityStorageError(
                    'Chain of responsibility registry storage unavailable')
            return self._public_record(updated)

    acknowledge_party = acknowledge_record
    acknowledge = acknowledge_record

    def revoke_record(
            self, tenant_id, party_record_id, *, actor=None, reason=None,
            at=None, **extra):
        if extra:
            raise ChainOfResponsibilityValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        party_record_id = _clean_record_id(party_record_id)
        cleaned_actor = _clean_actor(actor)
        cleaned_reason = _clean_reason(reason)
        instant = self._resolve_instant(at)
        timestamp = _iso(instant)
        self._require_open()
        with self._lock:
            try:
                self._db.execute('BEGIN IMMEDIATE')
                row = self._fetch_record_locked(tenant_id, party_record_id)
                if row is None:
                    self._rollback_quietly()
                    raise ChainOfResponsibilityNotFoundError(
                        'Party responsibility record not found')
                old_status = row['status']
                if old_status == 'revoked':
                    self._rollback_quietly()
                    raise ChainOfResponsibilityStateError(
                        'Party responsibility record is already revoked')
                if old_status == 'pending':
                    self._rollback_quietly()
                    raise ChainOfResponsibilityStateError(
                        'Pending party responsibility record must be '
                        'acknowledged before revocation')
                if old_status != 'acknowledged':
                    self._rollback_quietly()
                    raise ChainOfResponsibilityTransitionError(
                        'Party responsibility record status transition is not '
                        'allowed')
                revision = row['revision'] + 1
                self._db.execute(
                    f'UPDATE {PARTY_RECORDS_TABLE} SET status=?, revision=?,'
                    ' updated_by=?, updated_at=?, revoked_by=?, revoked_at=?,'
                    ' revocation_reason=?'
                    ' WHERE tenant_id=? AND party_record_id=?',
                    ('revoked', revision, cleaned_actor, timestamp,
                     cleaned_actor, timestamp, cleaned_reason, tenant_id,
                     party_record_id))
                self._append_history_locked(
                    tenant_id, party_record_id, 'revoked', cleaned_actor,
                    timestamp,
                    {'previous_status': old_status, 'status': 'revoked',
                     'reason': cleaned_reason, 'revision': revision})
                self._db.commit()
                updated = self._fetch_record_locked(
                    tenant_id, party_record_id)
            except ChainOfResponsibilityRegistryError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise ChainOfResponsibilityStorageError(
                    'Chain of responsibility registry storage unavailable'
                ) from None
            if updated is None:
                raise ChainOfResponsibilityStorageError(
                    'Chain of responsibility registry storage unavailable')
            return self._public_record(updated)

    revoke_party = revoke_record
    revoke = revoke_record

    def list_history(
            self, tenant_id, party_record_id=None, *, action=None,
            limit=DEFAULT_LIST_LIMIT, offset=0):
        tenant_id = _clean_tenant_id(tenant_id)
        if party_record_id is not None:
            party_record_id = _clean_record_id(party_record_id)
        if action is not None and action not in EVENT_ACTIONS:
            raise ChainOfResponsibilityValidationError(
                'action must be one of: ' + ', '.join(EVENT_ACTIONS))
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if party_record_id is not None:
            clauses.append('party_record_id=?')
            params.append(party_record_id)
        if action is not None:
            clauses.append('action=?')
            params.append(action)
        query = (f'SELECT * FROM {PARTY_EVENTS_TABLE}'
                 ' WHERE ' + ' AND '.join(clauses) +
                 ' ORDER BY event_id ASC LIMIT ? OFFSET ?')
        params.extend([limit, offset])
        self._require_open()
        with self._lock:
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error:
                raise ChainOfResponsibilityStorageError(
                    'Chain of responsibility registry storage unavailable'
                ) from None
        return [self._history_record(row) for row in rows]

    def list_events(self, tenant_id, party_record_id=None, *, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        return self.list_history(
            tenant_id, party_record_id, action=action, limit=limit,
            offset=offset)

    def list_audit(self, tenant_id, party_record_id=None, *, action=None,
                   limit=DEFAULT_LIST_LIMIT, offset=0):
        return self.list_history(
            tenant_id, party_record_id, action=action, limit=limit,
            offset=offset)

    def get_history(self, tenant_id, party_record_id, *, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        return self.list_history(
            tenant_id, party_record_id, action=action, limit=limit,
            offset=offset)


PilotChainOfResponsibilityStore = PilotChainOfResponsibilityRegistry
ChainOfResponsibilityRegistry = PilotChainOfResponsibilityRegistry
ChainOfResponsibilityStore = PilotChainOfResponsibilityRegistry

__all__ = [
    'PARTY_RECORDS_TABLE',
    'PARTY_EVENTS_TABLE',
    'PARTY_RECORD_ID_PREFIX',
    'PARTY_RECORD_ID_PATTERN',
    'PARTY_ROLES',
    'STATUSES',
    'LEGAL_TRANSITIONS',
    'EVENT_ACTIONS',
    'STATEMENT_ONLY_NOTICE',
    'DEFAULT_MAX_RECORDS_PER_TENANT',
    'HARD_MAX_RECORDS_PER_TENANT',
    'MAX_TENANT_ID_LENGTH',
    'MAX_ID_LENGTH',
    'MAX_LABEL_CHARS',
    'MAX_STATEMENT_CHARS',
    'MAX_ACTOR_CHARS',
    'MAX_REASON_CHARS',
    'DEFAULT_LIST_LIMIT',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'ID_ALLOCATION_ATTEMPTS',
    'REDACTED',
    'ChainOfResponsibilityRegistryError',
    'ChainOfResponsibilityValidationError',
    'ChainOfResponsibilitySecretError',
    'ChainOfResponsibilityNotFoundError',
    'ChainOfResponsibilityStateError',
    'ChainOfResponsibilityTransitionError',
    'ChainOfResponsibilityLimitError',
    'ChainOfResponsibilityStorageError',
    'PilotChainOfResponsibilityRegistry',
    'PilotChainOfResponsibilityStore',
    'ChainOfResponsibilityRegistry',
    'ChainOfResponsibilityStore',
]

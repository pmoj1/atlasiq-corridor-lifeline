"""Tenant-scoped pilot contract registry backend (A354, stdlib only).

Audit of existing provisioning/legal-hold/consent code before this module
(2026-12-21):
- ``pilot_tenant_provisioning.py`` (A296) manages founder tenant creation,
  tenant active/disabled state and auto-disabled user restoration around
  ``TenantAuthStore``; it has no contract term dates, renewal notice days,
  contract lifecycle status, expiry/renewal-due detection or document
  reference labels.
- ``pilot_legal_holds.py`` (A342) is a tenant-scoped legal-hold registry with
  allow-listed hold scopes/reason codes/roles, place/release confirmation and
  deletion/export hold checks; it is not a contract record registry.
- ``pilot_consent_registry.py`` (A335) stores consent document versions,
  acknowledgements and withdrawals; it has no pilot contract records, terms,
  renewal notice/expiry detection or document reference labels.
- Other tenant registries (onboarding, residency, quota, access reviews,
  support grants, etc.) and ``tenant_audit.py``/``tenant_auth.py`` are
  unrelated stores/audit primitives. Repo-wide grep found no pilot contract
  registry/term/renewal-due capability and no ``pilot_contracts.py``. A354
  therefore adds ONE new standalone stdlib module + NEW tests only, importing
  only existing ``prepare_private_sqlite`` from ``tenant_auth.py``; no
  ``mining_server.py``, CLI, provisioning/legal-hold/consent file or other
  lane file is edited.

The registry stores operational contract metadata only: caller-supplied
synthetic labels, term timestamps, renewal notice days, lifecycle state,
document reference labels (identifier labels only — never document bytes,
file contents, URLs, hashes, prices, currency, customer names or free-text
notes are accepted, stored or generated) and append-only structural audit
events. No email, signing, network/provider, deployment or spending action is
performed; no prices, customer commitments or invented customer/licence
values exist.

``PilotContractRegistry(path, *, now=None, id_generator=None)`` stores records
in a caller-supplied private SQLite file prepared via ``prepare_private_sqlite``
(0600 file / 0700 parent; ``:memory:`` supported; wiring should pass the
existing private ``pilot.sqlite3`` so existing backup/restore snapshots cover
it) with two tables:
- ``pilot_contracts``: composite key ``(tenant_id, contract_id)``, generated
  ``contract_id`` ``ctr_`` + 24 hex (optional deterministic ``id_generator``
  with 5-attempt collision retry; same names/ids may exist independently in
  different tenants), bounded lowercase ``name``, raw lifecycle state in
  ``draft``/``active``/``terminated``, finite ``term_start``/``term_end`` with
  ``term_end > term_start``, non-negative integer ``renewal_notice_days``
  (0..3650; no default invented), canonical sorted JSON list of unique
  ``document_references`` labels (0..50 labels, safe bounded label pattern),
  ``created_at``/``created_by`` and optional ``activated_at``/``activated_by``/
  ``terminated_at``/``terminated_by``. SQLite triggers abort DELETE and abort
  any UPDATE except valid lifecycle transitions (draft->active with activation
  metadata, or draft/active->terminated with termination metadata) while all
  immutable fields stay identical.
- ``pilot_contract_events``: append-only chronological audit history (SQLite
  no-update/no-delete triggers) for actions ``contract_created``,
  ``contract_activated`` and ``contract_terminated`` with tenant/contract/
  action/actor/at and safe structural JSON detail (term/renewal metadata or
  previous status only; no secrets/free-text/content).

Public API:
- ``renewal_due_at(term_end, renewal_notice_days)`` is a pure deterministic
  helper returning ``term_end - renewal_notice_days * 86400`` (finite numeric
  seconds) with the same validation as contracts.
- ``create_contract(tenant_id, name, *, term_start, term_end,
  renewal_notice_days, document_references=None, actor)`` validates all
  inputs, creates a ``draft`` contract with the canonical document reference
  labels and appends a ``contract_created`` event atomically; returns the
  public contract record.
- ``activate_contract(tenant_id, contract_id, *, actor)`` transitions an
  own-tenant ``draft`` contract whose term has not ended (``now < term_end``)
  to ``active`` with ``activated_at=now``/``activated_by=actor`` and appends
  ``contract_activated``; missing/foreign ids raise generic
  ``ContractNotFoundError(\"Contract not found\")``; terminated -> state error
  ``Contract is terminated``; expired/active -> ``Contract has already
  expired`` when applicable else ``Contract is not in draft``; draft with
  already-ended term -> ``Contract term has already ended``. No state changes
  on errors.
- ``terminate_contract(tenant_id, contract_id, *, actor)`` terminates an
  own-tenant unexpired ``draft``/``active`` contract with
  ``terminated_at=now``/``terminated_by=actor`` and appends
  ``contract_terminated`` (preserving any activation metadata); repeating on
  an already ``terminated`` contract is an idempotent replay returning the
  original record with no new event; active contracts already at/after
  ``term_end`` raise ``Contract has already expired``; missing/foreign ids
  raise generic not-found without echoing ids/tenant/actor.
- Expiry/renewal-due detection uses the injected clock on every read:
  computed public ``status`` is ``terminated`` when raw state is terminated,
  ``draft`` when raw state is draft, ``expired`` when raw state is active and
  ``now >= term_end`` (exact boundary expired), otherwise ``active``. An
  active unexpired contract has ``is_renewal_due: True`` when
  ``now >= term_end - renewal_notice_days * 86400`` and ``now < term_end``;
  draft/terminated/expired contracts always have ``is_renewal_due: False`` and
  ``is_expired`` is True only for computed ``expired``. Public contract keys
  are ``contract_id``, ``tenant_id``, ``name``, ``status``, ``is_expired``,
  ``is_renewal_due``, ``term_start``, ``term_end``,
  ``renewal_notice_days``, ``renewal_due_at``, ``document_references``,
  ``created_at``, ``created_by``, ``activated_at``, ``activated_by``,
  ``terminated_at``, ``terminated_by``. No background job mutates status;
  clock-driven transitions are computed on read.
- ``get_contract(tenant_id, contract_id)`` returns own-tenant public contract
  metadata or ``None`` for missing/foreign ids. ``list_contracts(tenant_id, *,
  status=None, renewal_due=None, limit=200, offset=0)`` returns own-tenant
  public contracts ordered ``created_at DESC, contract_id ASC`` with optional
  computed-status filter (``draft``/``active``/``expired``/``terminated``),
  optional strict-boolean ``renewal_due`` filter and bounded pagination.
- ``list_events(tenant_id, *, contract_id=None, limit=200, offset=0)`` returns
  own-tenant chronological append-only audit events with optional contract
  filter and bounded pagination; event keys are ``event_id``, ``tenant_id``,
  ``contract_id``, ``action``, ``actor``, ``at``, ``detail``.

Strict tenant isolation: every contract/event query and mutation filters by
``tenant_id``; same contract names and generated contract ids may exist
independently across tenants; foreign/missing reads return ``None``/empty/
not-found generically; all errors are fixed secret-free messages that never
echo raw input, ids, tenant, actor, reference labels, term dates or other
caller values; unknown keyword arguments are rejected by Python signatures
and never stored. Clock/generator/storage failures fail closed with fixed
secret-free errors; files are private 0700/0600 and persist across reopen.
Synthetic tests only; **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import prepare_private_sqlite

CONTRACTS_TABLE = 'pilot_contracts'
EVENTS_TABLE = 'pilot_contract_events'
CONTRACT_ID_PREFIX = 'ctr_'
CONTRACT_ID_BYTES = 12
CONTRACT_ID_PATTERN = r'^ctr_[0-9a-f]{24}$'
_CONTRACT_ID_RE = re.compile(CONTRACT_ID_PATTERN)
NAME_PATTERN = r'^[a-z][a-z0-9_.-]{0,63}$'
_NAME_RE = re.compile(NAME_PATTERN)
DOCUMENT_LABEL_PATTERN = r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$'
_DOCUMENT_LABEL_RE = re.compile(DOCUMENT_LABEL_PATTERN)
RAW_STATES = ('draft', 'active', 'terminated')
LIFECYCLE_STATUSES = ('draft', 'active', 'expired', 'terminated')
EVENT_ACTIONS = (
    'contract_created', 'contract_activated', 'contract_terminated',
)
MAX_TENANT_ID_LENGTH = 200
MAX_NAME_LENGTH = 64
MAX_ACTOR_LENGTH = 254
MAX_RENEWAL_NOTICE_DAYS = 3650
MAX_DOCUMENT_REFERENCES = 50
SECONDS_PER_DAY = 86400.0
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {CONTRACTS_TABLE} (
    tenant_id TEXT NOT NULL,
    contract_id TEXT NOT NULL,
    name TEXT NOT NULL,
    raw_state TEXT NOT NULL CHECK(raw_state IN ('draft','active','terminated')),
    term_start REAL NOT NULL,
    term_end REAL NOT NULL,
    renewal_notice_days INTEGER NOT NULL CHECK(renewal_notice_days >= 0),
    document_references TEXT NOT NULL,
    created_at REAL NOT NULL,
    created_by TEXT NOT NULL,
    activated_at REAL,
    activated_by TEXT,
    terminated_at REAL,
    terminated_by TEXT,
    PRIMARY KEY(tenant_id, contract_id),
    CHECK(term_end > term_start)
);
CREATE INDEX IF NOT EXISTS idx_pilot_contracts_tenant
    ON {CONTRACTS_TABLE}(tenant_id, created_at DESC, contract_id);
CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    contract_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN (
        'contract_created', 'contract_activated', 'contract_terminated')),
    actor TEXT NOT NULL,
    at REAL NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_contract_events_tenant
    ON {EVENTS_TABLE}(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_contracts_no_delete
    BEFORE DELETE ON {CONTRACTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot contract records are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_contracts_lifecycle_only
    BEFORE UPDATE ON {CONTRACTS_TABLE}
    WHEN NOT (
        NEW.tenant_id = OLD.tenant_id
        AND NEW.contract_id = OLD.contract_id
        AND NEW.name = OLD.name
        AND NEW.term_start = OLD.term_start
        AND NEW.term_end = OLD.term_end
        AND NEW.renewal_notice_days = OLD.renewal_notice_days
        AND NEW.document_references = OLD.document_references
        AND NEW.created_at = OLD.created_at
        AND NEW.created_by = OLD.created_by
        AND (
            (OLD.raw_state = 'draft' AND NEW.raw_state = 'active'
             AND NEW.activated_at IS NOT NULL
             AND NEW.activated_by IS NOT NULL
             AND NEW.terminated_at IS NULL
             AND NEW.terminated_by IS NULL)
            OR
            ((OLD.raw_state = 'draft' OR OLD.raw_state = 'active')
             AND NEW.raw_state = 'terminated'
             AND NEW.terminated_at IS NOT NULL
             AND NEW.terminated_by IS NOT NULL
             AND NEW.activated_at IS OLD.activated_at
             AND NEW.activated_by IS OLD.activated_by)
        )
    )
    BEGIN SELECT RAISE(ABORT, 'pilot contract records are immutable except lifecycle transitions'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_contract_events_no_update
    BEFORE UPDATE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot contract events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_contract_events_no_delete
    BEFORE DELETE ON {EVENTS_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot contract events are append-only'); END;
"""


class ContractError(ValueError):
    """Safe base error for pilot contract registry operations."""


class ContractValidationError(ContractError):
    """Invalid identifier/name/term/notice/label/query input (no raw echo)."""


class ContractNotFoundError(ContractError):
    """Generic own-tenant contract-not-found error (foreign and missing alike)."""


class ContractStateError(ContractError):
    """Requested lifecycle transition is not allowed for the current state."""


class ContractStorageError(ContractError):
    """Private contract storage is unavailable or failed safely."""


def _clean_text(value, label, max_length):
    if not isinstance(value, str) or not value or value != value.strip():
        raise ContractValidationError(label + " is invalid")
    if len(value) > max_length or any(
            ord(char) < 32 or ord(char) == 127 or char.isspace()
            for char in value):
        raise ContractValidationError(label + " is invalid")
    return value


def _clean_tenant_id(value):
    return _clean_text(value, "tenant_id", MAX_TENANT_ID_LENGTH)


def _clean_actor(value):
    return _clean_text(value, "actor", MAX_ACTOR_LENGTH)


def _clean_name(value):
    if (not isinstance(value, str) or len(value) > MAX_NAME_LENGTH
            or not _NAME_RE.fullmatch(value)):
        raise ContractValidationError("name is invalid")
    return value


def _clean_contract_id(value):
    if not isinstance(value, str) or not _CONTRACT_ID_RE.fullmatch(value):
        raise ContractValidationError("contract_id is invalid")
    return value


def _clean_term_instant(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ContractValidationError(label + " must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ContractValidationError(
            label + " must be a finite number") from None
    if not math.isfinite(number):
        raise ContractValidationError(label + " must be a finite number")
    return number


def _clean_renewal_notice_days(value):
    if (type(value) is not int or value < 0
            or value > MAX_RENEWAL_NOTICE_DAYS):
        raise ContractValidationError(
            "renewal_notice_days must be an integer from 0 to %d"
            % MAX_RENEWAL_NOTICE_DAYS)
    return value


def _clean_document_references(value):
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise ContractValidationError(
            "document_references must be a list of unique labels")
    if len(value) > MAX_DOCUMENT_REFERENCES:
        raise ContractValidationError(
            "document_references contains too many entries")
    cleaned = []
    for label in value:
        if (not isinstance(label, str) or not label
                or not _DOCUMENT_LABEL_RE.fullmatch(label)):
            raise ContractValidationError(
                "document_references contains an invalid label")
        if label in cleaned:
            raise ContractValidationError(
                "document_references contains duplicate entries")
        cleaned.append(label)
    return sorted(cleaned)


def _clean_status_filter(value):
    if not isinstance(value, str) or value not in LIFECYCLE_STATUSES:
        raise ContractValidationError(
            "status must be one of: " + ", ".join(LIFECYCLE_STATUSES))
    return value


def _clean_renewal_filter(value):
    if type(value) is not bool:
        raise ContractValidationError("renewal_due must be a boolean")
    return value


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_QUERY_LIMIT:
        raise ContractValidationError(
            "limit must be an integer from 1 to %d" % MAX_QUERY_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_QUERY_OFFSET:
        raise ContractValidationError(
            "offset must be an integer from 0 to %d" % MAX_QUERY_OFFSET)
    return limit, offset


def _coerce_clock(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ContractError("Contract clock is invalid")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ContractError("Contract clock is invalid") from None
    if not math.isfinite(number):
        raise ContractError("Contract clock is invalid")
    return number


def renewal_due_at(term_end, renewal_notice_days):
    """Pure deterministic renewal-due instant from term end/notice days."""
    term_end = _clean_term_instant(term_end, "term_end")
    notice_days = _clean_renewal_notice_days(renewal_notice_days)
    value = term_end - notice_days * SECONDS_PER_DAY
    if not math.isfinite(value):
        raise ContractValidationError("term_end must be a finite number")
    return value


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


class PilotContractRegistry:
    """Private SQLite-backed tenant-scoped pilot contract registry."""

    def __init__(self, path, *, now=None, id_generator=None):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise ContractValidationError('now must be callable')
        self._id_generator = id_generator
        if id_generator is not None and not callable(id_generator):
            raise ContractValidationError('id_generator must be callable')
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
            raise ContractStorageError(
                'Contract storage unavailable') from None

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
            raise ContractStorageError('Contract storage unavailable')

    def _rollback_quietly(self):
        try:
            self._db.rollback()
        except sqlite3.Error:
            pass

    def _now_epoch(self):
        try:
            value = self._now()
        except Exception:
            raise ContractError("Contract clock is invalid") from None
        return _coerce_clock(value)

    def _new_contract_id(self):
        if self._id_generator is None:
            return CONTRACT_ID_PREFIX + secrets.token_hex(CONTRACT_ID_BYTES)
        try:
            value = self._id_generator()
        except Exception:
            raise ContractError("Contract id generator is invalid") from None
        if not isinstance(value, str) or not _CONTRACT_ID_RE.fullmatch(value):
            raise ContractError("Contract id generator is invalid")
        return value

    @staticmethod
    def _decode_references(raw):
        try:
            labels = json.loads(raw)
        except (TypeError, ValueError):
            raise ContractStorageError(
                'Contract storage unavailable') from None
        if (not isinstance(labels, list)
                or any(not isinstance(label, str)
                       or not _DOCUMENT_LABEL_RE.fullmatch(label)
                       for label in labels)
                or len(labels) > MAX_DOCUMENT_REFERENCES
                or sorted(labels) != labels
                or len(set(labels)) != len(labels)):
            raise ContractStorageError('Contract storage unavailable')
        return labels

    @classmethod
    def _status_for_row(cls, row, now):
        raw = row['raw_state']
        if raw not in RAW_STATES:
            raise ContractStorageError('Contract storage unavailable')
        if raw == 'terminated':
            return 'terminated', False, False
        if raw == 'draft':
            return 'draft', False, False
        if now >= row['term_end']:
            return 'expired', True, False
        due = (now >= float(row['term_end'])
               - int(row['renewal_notice_days']) * SECONDS_PER_DAY)
        return 'active', False, due

    @classmethod
    def _public_contract(cls, row, now):
        status, is_expired, is_renewal_due = cls._status_for_row(row, now)
        references = cls._decode_references(row['document_references'])
        return {
            'contract_id': row['contract_id'],
            'tenant_id': row['tenant_id'],
            'name': row['name'],
            'status': status,
            'is_expired': is_expired,
            'is_renewal_due': is_renewal_due,
            'term_start': row['term_start'],
            'term_end': row['term_end'],
            'renewal_notice_days': int(row['renewal_notice_days']),
            'renewal_due_at': (
                float(row['term_end'])
                - int(row['renewal_notice_days']) * SECONDS_PER_DAY),
            'document_references': references,
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'activated_at': row['activated_at'],
            'activated_by': row['activated_by'],
            'terminated_at': row['terminated_at'],
            'terminated_by': row['terminated_by'],
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise ContractStorageError(
                'Contract storage unavailable') from None
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'contract_id': row['contract_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def _append_event_locked(self, tenant_id, contract_id, action, actor, at,
                             detail):
        try:
            self._db.execute(
                "INSERT INTO " + EVENTS_TABLE +
                "(tenant_id,contract_id,action,actor,at,detail)"
                " VALUES(?,?,?,?,?,?)",
                (tenant_id, contract_id, action, actor, at,
                 _canonical_json(detail)))
        except sqlite3.Error:
            raise ContractStorageError(
                'Contract storage unavailable') from None

    def _fetch_contract_locked(self, tenant_id, contract_id):
        try:
            return self._db.execute(
                "SELECT * FROM " + CONTRACTS_TABLE +
                " WHERE tenant_id=? AND contract_id=?",
                (tenant_id, contract_id)).fetchone()
        except sqlite3.Error:
            raise ContractStorageError(
                'Contract storage unavailable') from None

    def create_contract(self, tenant_id, name, *, term_start, term_end,
                        renewal_notice_days, actor, document_references=None):
        """Create one own-tenant draft pilot contract record."""
        tenant_id = _clean_tenant_id(tenant_id)
        name = _clean_name(name)
        term_start = _clean_term_instant(term_start, "term_start")
        term_end = _clean_term_instant(term_end, "term_end")
        if term_end <= term_start:
            raise ContractValidationError(
                "term_end must be after term_start")
        notice_days = _clean_renewal_notice_days(renewal_notice_days)
        references = _clean_document_references(document_references)
        actor = _clean_actor(actor)
        due_at = renewal_due_at(term_end, notice_days)
        references_json = _canonical_json(references)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            created_detail = {
                'term_start': term_start,
                'term_end': term_end,
                'renewal_notice_days': notice_days,
                'renewal_due_at': due_at,
                'document_reference_count': len(references),
            }
            for _attempt in range(5):
                contract_id = self._new_contract_id()
                try:
                    self._db.execute("BEGIN IMMEDIATE")
                    self._db.execute(
                        "INSERT INTO " + CONTRACTS_TABLE +
                        "(tenant_id,contract_id,name,raw_state,term_start,"
                        "term_end,renewal_notice_days,document_references,"
                        "created_at,created_by,activated_at,activated_by,"
                        "terminated_at,terminated_by)"
                        " VALUES(?,?,?,'draft',?,?,?,?,?,?,NULL,NULL,NULL,NULL)",
                        (tenant_id, contract_id, name, term_start, term_end,
                         notice_days, references_json, now, actor))
                    self._append_event_locked(
                        tenant_id, contract_id, "contract_created", actor,
                        now, created_detail)
                    row = self._fetch_contract_locked(tenant_id, contract_id)
                    self._db.commit()
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise ContractStorageError(
                        'Contract storage unavailable') from None
                return self._public_contract(row, now)
        raise ContractStorageError('Could not allocate contract id')

    def get_contract(self, tenant_id, contract_id):
        """Return own-tenant public contract metadata or None (foreign/missing)."""
        tenant_id = _clean_tenant_id(tenant_id)
        contract_id = _clean_contract_id(contract_id)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            row = self._fetch_contract_locked(tenant_id, contract_id)
            return None if row is None else self._public_contract(row, now)

    def list_contracts(self, tenant_id, *, status=None, renewal_due=None,
                       limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant contracts newest-first with computed filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if status is not None:
            status = _clean_status_filter(status)
        if renewal_due is not None:
            renewal_due = _clean_renewal_filter(renewal_due)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            try:
                rows = self._db.execute(
                    "SELECT * FROM " + CONTRACTS_TABLE +
                    " WHERE tenant_id=? ORDER BY created_at DESC,"
                    " contract_id ASC", (tenant_id,)).fetchall()
            except sqlite3.Error:
                raise ContractStorageError(
                    'Contract storage unavailable') from None
            items = [self._public_contract(row, now) for row in rows]
            if status is not None:
                items = [item for item in items if item['status'] == status]
            if renewal_due is not None:
                items = [item for item in items
                         if item['is_renewal_due'] is renewal_due]
            page = items[offset:offset + limit]
            return {'items': page, 'count': len(page)}

    def activate_contract(self, tenant_id, contract_id, *, actor):
        """Activate one own-tenant draft contract whose term has not ended."""
        tenant_id = _clean_tenant_id(tenant_id)
        contract_id = _clean_contract_id(contract_id)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            row = self._fetch_contract_locked(tenant_id, contract_id)
            if row is None:
                raise ContractNotFoundError("Contract not found")
            raw = row['raw_state']
            if raw == 'terminated':
                raise ContractStateError("Contract is terminated")
            if raw != 'draft':
                if now >= row['term_end']:
                    raise ContractStateError("Contract has already expired")
                raise ContractStateError("Contract is not in draft")
            if now >= row['term_end']:
                raise ContractStateError("Contract term has already ended")
            try:
                self._db.execute("BEGIN IMMEDIATE")
                self._db.execute(
                    "UPDATE " + CONTRACTS_TABLE +
                    " SET raw_state='active', activated_at=?, activated_by=?"
                    " WHERE tenant_id=? AND contract_id=? AND raw_state='draft'",
                    (now, actor, tenant_id, contract_id))
                self._append_event_locked(
                    tenant_id, contract_id, "contract_activated", actor, now,
                    {'previous_status': 'draft'})
                updated = self._fetch_contract_locked(tenant_id, contract_id)
                self._db.commit()
            except sqlite3.Error:
                self._rollback_quietly()
                raise ContractStorageError(
                    'Contract storage unavailable') from None
            return self._public_contract(updated, now)

    def terminate_contract(self, tenant_id, contract_id, *, actor):
        """Terminate one own-tenant unexpired draft/active contract; idempotent."""
        tenant_id = _clean_tenant_id(tenant_id)
        contract_id = _clean_contract_id(contract_id)
        actor = _clean_actor(actor)
        with self._lock:
            self._require_open()
            now = self._now_epoch()
            row = self._fetch_contract_locked(tenant_id, contract_id)
            if row is None:
                raise ContractNotFoundError("Contract not found")
            raw = row['raw_state']
            if raw == 'terminated':
                return self._public_contract(row, now)
            if raw == 'active' and now >= row['term_end']:
                raise ContractStateError("Contract has already expired")
            previous_status = 'draft' if raw == 'draft' else 'active'
            try:
                self._db.execute("BEGIN IMMEDIATE")
                self._db.execute(
                    "UPDATE " + CONTRACTS_TABLE +
                    " SET raw_state='terminated', terminated_at=?,"
                    " terminated_by=?"
                    " WHERE tenant_id=? AND contract_id=? AND raw_state=?",
                    (now, actor, tenant_id, contract_id, raw))
                self._append_event_locked(
                    tenant_id, contract_id, "contract_terminated", actor, now,
                    {'previous_status': previous_status})
                updated = self._fetch_contract_locked(tenant_id, contract_id)
                self._db.commit()
            except sqlite3.Error:
                self._rollback_quietly()
                raise ContractStorageError(
                    'Contract storage unavailable') from None
            return self._public_contract(updated, now)

    def list_events(self, tenant_id, *, contract_id=None,
                    limit=DEFAULT_QUERY_LIMIT, offset=0):
        """List own-tenant chronological append-only audit events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if contract_id is not None:
            contract_id = _clean_contract_id(contract_id)
        limit, offset = _clean_limit_offset(limit, offset)
        with self._lock:
            self._require_open()
            try:
                if contract_id is None:
                    rows = self._db.execute(
                        "SELECT * FROM " + EVENTS_TABLE +
                        " WHERE tenant_id=? ORDER BY event_id ASC"
                        " LIMIT ? OFFSET ?",
                        (tenant_id, limit, offset)).fetchall()
                else:
                    rows = self._db.execute(
                        "SELECT * FROM " + EVENTS_TABLE +
                        " WHERE tenant_id=? AND contract_id=?"
                        " ORDER BY event_id ASC LIMIT ? OFFSET ?",
                        (tenant_id, contract_id, limit, offset)).fetchall()
            except sqlite3.Error:
                raise ContractStorageError(
                    'Contract storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}


__all__ = [
    "CONTRACTS_TABLE",
    "CONTRACT_ID_PATTERN",
    "ContractError",
    "ContractNotFoundError",
    "ContractStateError",
    "ContractStorageError",
    "ContractValidationError",
    "DEFAULT_QUERY_LIMIT",
    "DOCUMENT_LABEL_PATTERN",
    "EVENTS_TABLE",
    "EVENT_ACTIONS",
    "LIFECYCLE_STATUSES",
    "MAX_DOCUMENT_REFERENCES",
    "MAX_QUERY_LIMIT",
    "MAX_QUERY_OFFSET",
    "MAX_RENEWAL_NOTICE_DAYS",
    "NAME_PATTERN",
    "PilotContractRegistry",
    "RAW_STATES",
    "renewal_due_at",
]

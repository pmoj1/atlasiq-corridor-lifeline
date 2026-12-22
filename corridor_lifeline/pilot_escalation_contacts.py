"""Tenant-scoped pilot escalation contact registry backend (A464, stdlib only).

Audit of existing pilot modules before adding this module (2026-12-22):
- ``pilot_escalation_policies.py`` (A381) stores tenant escalation policies
  (trigger/severity threshold labels, ordered role/delay steps, enabled/
  disabled lifecycle) and an opened-at next-step-due calculation. It is not a
  contact directory of role/channel labels, tiers 1-5 and acknowledgement
  timeout minutes, and has no ordered per-tenant escalation contact chain
  query. It was not edited or duplicated.
- ``pilot_support_sla.py`` (A449) evaluates support-ticket SLA targets and
  escalation states from ticket-shaped records; it is not a contact registry.
- ``pilot_support_tickets.py`` (A446) stores ticket/comment histories;
  ``pilot_incidents.py`` (A321), ``pilot_notification_prefs.py`` (A338),
  ``pilot_notification_prefs`` channels/quiet hours and other recent tenant
  registries share established private-SQLite 0600/0700, bounded label,
  injected-clock, append-only event, strict tenant isolation and fixed
  secret-free error patterns without providing this contact chain capability.
  Repo-wide grep found no escalation contact registry and suggested NEW paths
  ``corridor_lifeline/pilot_escalation_contacts.py`` and
  ``tests/test_pilot_escalation_contacts.py`` were absent. A464 adds ONE new
  standalone module + NEW synthetic tests; no ``mining_server.py``, OpenAPI,
  CLI, sibling module/file/row or frontend/UI/styles/templates is edited.

Honesty and privacy boundary (labels only; no real people or sending):
Every role label, channel label, tier, timeout minute value, actor and
timestamp is caller-supplied synthetic input. Records are opaque labels only:
there are NO real names, contact details, email addresses, phone numbers,
pager numbers, responder identities, customer data, free-text notes, secrets,
prices or licences stored or claimed. This module never sends a message,
email, page, notification or webhook, never contacts anyone, performs no
deployment/DNS/network/provider/spending/signup action and makes no external
call. Public contacts/events carry ``record_source='caller_supplied_synthetic'``,
``labels_only=True``, ``synthetic_only=True``, ``real_person_claimed=False``,
``contact_details_collected=False``, ``message_sent=False``,
``notification_sent=False`` and ``external_calls=0``. Synthetic local SQLite
fixtures only. **NOT YET READY FOR PILOTS** retained.

Public contract:
- Constants: ``CONTACTS_TABLE='pilot_escalation_contacts'``,
  ``EVENTS_TABLE='pilot_escalation_contact_events'``,
  ``CONTACT_ID_PREFIX='esc_'``, ``CONTACT_ID_PATTERN=r'^esc_[0-9a-f]{24}$'``,
  ``MIN_TIER=1``, ``MAX_TIER=5``,
  ``MIN_ACKNOWLEDGEMENT_TIMEOUT_MINUTES=1``,
  ``MAX_ACKNOWLEDGEMENT_TIMEOUT_MINUTES=10080``,
  ``EVENT_ACTIONS=('created',)``,
  ``RECORD_SOURCE='caller_supplied_synthetic'``,
  ``DEFAULT_MAX_CONTACTS_PER_TENANT=5000`` /
  ``HARD_MAX_CONTACTS_PER_TENANT=20000``, label/actor/list bounds,
  ``LABEL_ONLY_NOTICE=...`` and ``REDACTED='[REDACTED]'``.
- ``PilotEscalationContactRegistry(path, *, now=None, id_generator=None,
  max_contacts_per_tenant=5000)`` (aliases ``EscalationContactRegistry``,
  ``PilotEscalationContactStore``, ``EscalationContactStore``) stores
  own-tenant contacts and append-only audit events in private SQLite tables
  ``pilot_escalation_contacts`` and ``pilot_escalation_contact_events`` via
  ``prepare_private_sqlite`` (0600 file / 0700 directory; ``:memory:``;
  context manager; idempotent close; invalid/empty/directory/symlink paths
  rejected before touching parents; closed stores refuse work). Future wiring
  should pass the existing private ``pilot.sqlite3`` path so existing backup/
  restore snapshots cover both tables without a database file. SQLite triggers
  reject DELETE/UPDATE of immutable contact rows and DELETE/UPDATE of
  append-only event rows.
- ``create_contact(tenant_id, *, role_label, tier, channel_label,
  acknowledgement_timeout_minutes, actor=None, at=None, contact_id=None,
  **extra)`` validates clean trimmed UTF-8/control-free secret/PII-free bounded
  role/channel labels (max 160; email/phone/URL/secret patterns rejected),
  strict integer ``tier`` 1..5 (bool/float/string rejected), strict integer
  ``acknowledgement_timeout_minutes`` 1..10080 (bool/float/string rejected),
  bounded actor (default ``system``; secret/PII/URL-like actor stored
  ``[REDACTED]``), injected clock/explicit aware ``at`` and optional explicit
  ``esc_<24hex>`` id. Extra fields rejected fixed ``Unsupported fields are not
  accepted``. Generates ``esc_``+24 lowercase hex ids via optional
  deterministic ``id_generator(prefix)`` with bounded collision retry;
  duplicate explicit id in caller tenant raises ``EscalationContactConflictError
  ('Escalation contact already exists')`` no mutation; same ids/labels/tiers
  may exist independently across tenants; per-tenant total cap enforced
  transactionally. Atomically creates one immutable contact record + one
  ``created`` event; failures write neither record nor event. Public contact
  keys: ``contact_id``, ``tenant_id``, ``role_label``, ``tier``,
  ``channel_label``, ``acknowledgement_timeout_minutes``, ``created_at``,
  ``created_by``, ``record_source``, ``labels_only=True``,
  ``synthetic_only=True``, ``real_person_claimed=False``,
  ``contact_details_collected=False``, ``message_sent=False``,
  ``notification_sent=False`` and ``external_calls=0``.
- Queries: ``get_contact(tenant_id, contact_id)`` returns own public contact or
  ``None`` foreign/missing. ``list_contacts(tenant_id, *, tier=None,
  channel_label=None, role_label=None, limit=200, offset=0)`` returns
  ``{'items','count'}`` own-tenant contacts newest-created first
  (``created_at DESC, contact_id ASC``) with validated filters and strict
  bounded pagination. ``escalation_chain(tenant_id, *, channel_label=None,
  min_tier=None, max_tier=None, limit=200, offset=0)`` (alias ``chain``)
  returns own-tenant deterministic ordered escalation chain:
  ``{'tenant_id','items','count','ordered_by':['tier ASC',
  'acknowledgement_timeout_minutes ASC','contact_id ASC'],
  'synthetic_only':True,'external_calls':0}`` with validated optional
  channel/tier-range filters and strict pagination; missing/foreign tenant
  cannot see other tenants' contacts. ``list_events(tenant_id, *,
  contact_id=None, action=None, limit=200, offset=0)`` (aliases
  ``list_history``/``list_audit``) returns chronological own-tenant
  append-only events fixed keys ``event_id``, ``tenant_id``, ``contact_id``,
  ``action``, ``actor``, ``at``, ``detail`` (labels/tier/timeout structural
  detail only).
- Fixed secret-free errors (validation/secret/PII/conflict/notfound/limit/
  storage/clock/id-generator) carry status/code and never echo raw inputs,
  ids, labels, secrets or paths. Imports only stdlib plus existing
  ``tenant_auth.prepare_private_sqlite``; no network/email/provider/deploy/
  external call occurs. **NOT YET READY FOR PILOTS** retained.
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

CONTACTS_TABLE = 'pilot_escalation_contacts'
EVENTS_TABLE = 'pilot_escalation_contact_events'
CONTACT_ID_PREFIX = 'esc_'
CONTACT_ID_PATTERN = r'^esc_[0-9a-f]{24}$'
MIN_TIER = 1
MAX_TIER = 5
MIN_ACKNOWLEDGEMENT_TIMEOUT_MINUTES = 1
MAX_ACKNOWLEDGEMENT_TIMEOUT_MINUTES = 10080
EVENT_ACTIONS = ('created',)
RECORD_SOURCE = 'caller_supplied_synthetic'
DEFAULT_MAX_CONTACTS_PER_TENANT = 5000
HARD_MAX_CONTACTS_PER_TENANT = 20000
MAX_TENANT_ID_LENGTH = 200
MAX_LABEL_CHARS = 160
MAX_ACTOR_CHARS = 254
DEFAULT_LIST_LIMIT = 200
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
ID_ALLOCATION_ATTEMPTS = 8
REDACTED = '[REDACTED]'
LABEL_ONLY_NOTICE = (
    'Synthetic caller-supplied escalation role/channel labels, tiers and '
    'timeout minutes only; no real people, contact details, message sending, '
    'notification delivery, certification, compliance or live paging is '
    'claimed or performed.'
)

_CONTACT_ID_RE = re.compile(CONTACT_ID_PATTERN)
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
CREATE TABLE IF NOT EXISTS pilot_escalation_contacts (
    tenant_id TEXT NOT NULL,
    contact_id TEXT NOT NULL,
    role_label TEXT NOT NULL,
    role_key TEXT NOT NULL,
    tier INTEGER NOT NULL CHECK(tier >= 1 AND tier <= 5),
    channel_label TEXT NOT NULL,
    channel_key TEXT NOT NULL,
    acknowledgement_timeout_minutes INTEGER NOT NULL CHECK(
        acknowledgement_timeout_minutes >= 1
        AND acknowledgement_timeout_minutes <= 10080),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(tenant_id, contact_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_escalation_contacts_chain
    ON pilot_escalation_contacts(
        tenant_id, tier ASC, acknowledgement_timeout_minutes ASC,
        contact_id ASC);
CREATE INDEX IF NOT EXISTS idx_pilot_escalation_contacts_created
    ON pilot_escalation_contacts(
        tenant_id, created_at DESC, contact_id ASC);
CREATE TABLE IF NOT EXISTS pilot_escalation_contact_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    contact_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('created')),
    actor TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pilot_escalation_contact_events_tenant
    ON pilot_escalation_contact_events(tenant_id, event_id);
CREATE TRIGGER IF NOT EXISTS trg_pilot_escalation_contacts_no_update
    BEFORE UPDATE ON pilot_escalation_contacts
    BEGIN SELECT RAISE(ABORT, 'pilot escalation contacts are immutable'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_escalation_contacts_no_delete
    BEFORE DELETE ON pilot_escalation_contacts
    BEGIN SELECT RAISE(ABORT, 'pilot escalation contacts are retained'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_escalation_contact_events_no_update
    BEFORE UPDATE ON pilot_escalation_contact_events
    BEGIN SELECT RAISE(ABORT, 'pilot escalation contact events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_escalation_contact_events_no_delete
    BEFORE DELETE ON pilot_escalation_contact_events
    BEGIN SELECT RAISE(ABORT, 'pilot escalation contact events are append-only'); END;
"""


class EscalationContactError(ValueError):
    """Fixed, secret-free escalation contact error base."""

    status = 400
    code = 'escalation_contact_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class EscalationContactValidationError(EscalationContactError):
    status = 422
    code = 'escalation_contact_validation_error'


class EscalationContactSecretError(EscalationContactValidationError):
    code = 'escalation_contact_secret_error'


class EscalationContactPIIError(EscalationContactValidationError):
    code = 'escalation_contact_pii_error'


class EscalationContactNotFoundError(EscalationContactError):
    status = 404
    code = 'escalation_contact_not_found'


class EscalationContactConflictError(EscalationContactError):
    status = 409
    code = 'escalation_contact_conflict'


class EscalationContactLimitError(EscalationContactError):
    status = 409
    code = 'escalation_contact_limit_error'


class EscalationContactStorageError(EscalationContactError):
    status = 503
    code = 'escalation_contact_storage_unavailable'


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
        raise EscalationContactValidationError(
            'A valid tenant_id is required')
    if _SECRET_TEXT.search(tenant_id):
        raise EscalationContactSecretError(
            'tenant_id must not contain secret-like values')
    if _PII_TEXT.search(tenant_id) or _URL_RE.search(tenant_id):
        raise EscalationContactPIIError(
            'tenant_id must not contain personal or contact-like values')
    return tenant_id


def _clean_label(value, label, max_chars=MAX_LABEL_CHARS):
    if not isinstance(value, str):
        raise EscalationContactValidationError(label + ' is required')
    if not _valid_utf8(value) or _has_control(value):
        raise EscalationContactValidationError(label + ' is invalid')
    cleaned = value.strip()
    if not cleaned:
        raise EscalationContactValidationError(label + ' is required')
    if len(cleaned) > max_chars:
        raise EscalationContactValidationError(
            label + ' must be at most %d characters' % max_chars)
    if _SECRET_TEXT.search(cleaned):
        raise EscalationContactSecretError(
            label + ' must not contain secret-like values')
    if _PII_TEXT.search(cleaned) or _URL_RE.search(cleaned):
        raise EscalationContactPIIError(
            label + ' must not contain personal or contact-like values')
    key = ' '.join(
        unicodedata.normalize('NFKC', cleaned).split()).casefold()
    if not key:
        raise EscalationContactValidationError(label + ' is invalid')
    return cleaned, key


def _clean_contact_id(value):
    if not isinstance(value, str) or _CONTACT_ID_RE.fullmatch(value) is None:
        raise EscalationContactValidationError('contact_id is invalid')
    return value


def _clean_tier(value):
    if type(value) is not int or not MIN_TIER <= value <= MAX_TIER:
        raise EscalationContactValidationError(
            'tier must be an integer from %d to %d' % (MIN_TIER, MAX_TIER))
    return value


def _clean_timeout(value):
    if (type(value) is not int
            or not MIN_ACKNOWLEDGEMENT_TIMEOUT_MINUTES <= value
            <= MAX_ACKNOWLEDGEMENT_TIMEOUT_MINUTES):
        raise EscalationContactValidationError(
            'acknowledgement_timeout_minutes must be an integer from %d to %d'
            % (MIN_ACKNOWLEDGEMENT_TIMEOUT_MINUTES,
               MAX_ACKNOWLEDGEMENT_TIMEOUT_MINUTES))
    return value


def _validate_action(value):
    if not isinstance(value, str) or value not in EVENT_ACTIONS:
        raise EscalationContactValidationError(
            'action must be one of: ' + ', '.join(EVENT_ACTIONS))
    return value


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str):
        raise EscalationContactValidationError('actor is invalid')
    if not _valid_utf8(actor) or _has_control(actor):
        raise EscalationContactValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_CHARS:
        raise EscalationContactValidationError('actor is invalid')
    if _contains_sensitive(cleaned):
        return REDACTED
    return cleaned


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_LIST_LIMIT:
        raise EscalationContactValidationError(
            'limit must be an integer from 1 to %d' % MAX_LIST_LIMIT)
    if type(offset) is not int or not 0 <= offset <= MAX_LIST_OFFSET:
        raise EscalationContactValidationError(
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


class PilotEscalationContactRegistry:
    """Private SQLite tenant escalation contact registry + audit events."""

    def __init__(self, path, *, now=None, id_generator=None,
                 max_contacts_per_tenant=DEFAULT_MAX_CONTACTS_PER_TENANT):
        try:
            self.path = Path(path)
        except (TypeError, ValueError):
            raise EscalationContactValidationError('path is invalid') from None
        if now is not None and not callable(now):
            raise EscalationContactValidationError('now must be callable')
        if id_generator is not None and not callable(id_generator):
            raise EscalationContactValidationError(
                'id_generator must be callable')
        if (type(max_contacts_per_tenant) is not int
                or not 1 <= max_contacts_per_tenant
                <= HARD_MAX_CONTACTS_PER_TENANT):
            raise EscalationContactValidationError(
                'max_contacts_per_tenant must be an integer from 1 to %d'
                % HARD_MAX_CONTACTS_PER_TENANT)
        self._now = time.time if now is None else now
        self._id_generator = id_generator
        self.max_contacts_per_tenant = max_contacts_per_tenant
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
            raise EscalationContactStorageError(
                'Escalation contact registry storage unavailable') from None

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
            raise EscalationContactStorageError(
                'Escalation contact registry storage unavailable')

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
                raise EscalationContactError(
                    'Escalation contact clock is invalid') from None
            try:
                return _parse_instant(value)
            except ValueError:
                raise EscalationContactError(
                    'Escalation contact clock is invalid') from None
        try:
            return _parse_instant(at)
        except ValueError:
            raise EscalationContactValidationError(
                'at must be a timezone-aware timestamp') from None

    def _new_contact_id(self):
        if self._id_generator is None:
            return CONTACT_ID_PREFIX + secrets.token_hex(12)
        try:
            value = self._id_generator(CONTACT_ID_PREFIX)
        except Exception:
            raise EscalationContactError(
                'Escalation contact id generator is invalid') from None
        if (not isinstance(value, str)
                or _CONTACT_ID_RE.fullmatch(value) is None):
            raise EscalationContactError(
                'Escalation contact id generator is invalid')
        return value

    @staticmethod
    def _fetch_locked(db, tenant_id, contact_id):
        try:
            return db.execute(
                'SELECT * FROM ' + CONTACTS_TABLE +
                ' WHERE tenant_id=? AND contact_id=?',
                (tenant_id, contact_id)).fetchone()
        except sqlite3.Error:
            raise EscalationContactStorageError(
                'Escalation contact registry storage unavailable') from None

    @staticmethod
    def _append_event_locked(db, tenant_id, contact_id, actor, at, detail):
        try:
            db.execute(
                'INSERT INTO ' + EVENTS_TABLE +
                '(tenant_id,contact_id,action,actor,at,detail)'
                " VALUES(?,?,'created',?,?,?)",
                (tenant_id, contact_id, actor, at, _canonical_json(detail)))
        except (TypeError, ValueError, sqlite3.Error):
            raise EscalationContactStorageError(
                'Escalation contact registry storage unavailable') from None

    @staticmethod
    def _public_contact(row):
        return {
            'contact_id': row['contact_id'],
            'tenant_id': row['tenant_id'],
            'role_label': row['role_label'],
            'tier': int(row['tier']),
            'channel_label': row['channel_label'],
            'acknowledgement_timeout_minutes':
                int(row['acknowledgement_timeout_minutes']),
            'created_at': row['created_at'],
            'created_by': row['created_by'],
            'record_source': RECORD_SOURCE,
            'labels_only': True,
            'synthetic_only': True,
            'real_person_claimed': False,
            'contact_details_collected': False,
            'message_sent': False,
            'notification_sent': False,
            'external_calls': 0,
        }

    @staticmethod
    def _event_record(row):
        try:
            detail = json.loads(row['detail'])
        except (TypeError, ValueError):
            raise EscalationContactStorageError(
                'Escalation contact registry storage unavailable') from None
        if not isinstance(detail, dict):
            raise EscalationContactStorageError(
                'Escalation contact registry storage unavailable')
        return {
            'event_id': int(row['event_id']),
            'tenant_id': row['tenant_id'],
            'contact_id': row['contact_id'],
            'action': row['action'],
            'actor': row['actor'],
            'at': row['at'],
            'detail': detail,
        }

    def create_contact(self, tenant_id, *, role_label, tier, channel_label,
                       acknowledgement_timeout_minutes, actor=None, at=None,
                       contact_id=None, **extra):
        """Create one immutable own-tenant escalation contact + created event."""
        if extra:
            raise EscalationContactValidationError(
                'Unsupported fields are not accepted')
        tenant_id = _clean_tenant_id(tenant_id)
        role_label, role_key = _clean_label(role_label, 'role_label')
        tier = _clean_tier(tier)
        channel_label, channel_key = _clean_label(
            channel_label, 'channel_label')
        timeout_minutes = _clean_timeout(acknowledgement_timeout_minutes)
        actor = _clean_actor(actor)
        explicit_id = contact_id is not None
        if explicit_id:
            contact_id = _clean_contact_id(contact_id)
        detail = {
            'role_label': role_label,
            'tier': tier,
            'channel_label': channel_label,
            'acknowledgement_timeout_minutes': timeout_minutes,
            'record_source': RECORD_SOURCE,
        }
        with self._lock:
            self._require_open()
            moment = self._resolve_moment(at)
            stamp = _iso(moment)
            for _attempt in range(ID_ALLOCATION_ATTEMPTS):
                candidate = (contact_id if explicit_id
                             else self._new_contact_id())
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    count_row = self._db.execute(
                        'SELECT COUNT(*) FROM ' + CONTACTS_TABLE +
                        ' WHERE tenant_id=?', (tenant_id,)).fetchone()
                    if int(count_row[0]) + 1 > self.max_contacts_per_tenant:
                        raise EscalationContactLimitError(
                            'Escalation contact limit reached for this tenant')
                    existing = self._fetch_locked(self._db, tenant_id, candidate)
                    if existing is not None:
                        self._db.rollback()
                        if explicit_id:
                            raise EscalationContactConflictError(
                                'Escalation contact already exists')
                        continue
                    self._db.execute(
                        'INSERT INTO ' + CONTACTS_TABLE +
                        '(tenant_id,contact_id,role_label,role_key,tier,'
                        'channel_label,channel_key,'
                        'acknowledgement_timeout_minutes,created_by,created_at)'
                        ' VALUES(?,?,?,?,?,?,?,?,?,?)',
                        (tenant_id, candidate, role_label, role_key, tier,
                         channel_label, channel_key, timeout_minutes, actor,
                         stamp))
                    self._append_event_locked(
                        self._db, tenant_id, candidate, actor, stamp, detail)
                    row = self._fetch_locked(self._db, tenant_id, candidate)
                    self._db.commit()
                    if row is None:
                        raise EscalationContactStorageError(
                            'Escalation contact registry storage unavailable')
                    return self._public_contact(row)
                except sqlite3.IntegrityError:
                    self._rollback_quietly()
                    if explicit_id:
                        raise EscalationContactConflictError(
                            'Escalation contact already exists') from None
                    continue
                except sqlite3.Error:
                    self._rollback_quietly()
                    raise EscalationContactStorageError(
                        'Escalation contact registry storage unavailable') from None
                except EscalationContactError:
                    self._rollback_quietly()
                    raise
            raise EscalationContactStorageError(
                'Could not allocate escalation contact id')

    def get_contact(self, tenant_id, contact_id):
        """Return one own-tenant public contact or None foreign/missing."""
        tenant_id = _clean_tenant_id(tenant_id)
        contact_id = _clean_contact_id(contact_id)
        with self._lock:
            self._require_open()
            row = self._fetch_locked(self._db, tenant_id, contact_id)
            return None if row is None else self._public_contact(row)

    def list_contacts(self, tenant_id, *, tier=None, channel_label=None,
                      role_label=None, limit=DEFAULT_LIST_LIMIT, offset=0):
        """List own-tenant contacts newest-created first with filters."""
        tenant_id = _clean_tenant_id(tenant_id)
        if tier is not None:
            tier = _clean_tier(tier)
        channel_key = None
        if channel_label is not None:
            channel_key = _clean_label(channel_label, 'channel_label')[1]
        role_key = None
        if role_label is not None:
            role_key = _clean_label(role_label, 'role_label')[1]
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        for column, value in (('tier', tier), ('channel_key', channel_key),
                              ('role_key', role_key)):
            if value is not None:
                clauses.append(column + '=?')
                params.append(value)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + CONTACTS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY created_at DESC, contact_id ASC'
                    ' LIMIT ? OFFSET ?', params + [limit, offset]).fetchall()
            except sqlite3.Error:
                raise EscalationContactStorageError(
                    'Escalation contact registry storage unavailable') from None
            items = [self._public_contact(row) for row in rows]
            return {'items': items, 'count': len(items)}

    def escalation_chain(self, tenant_id, *, channel_label=None, min_tier=None,
                         max_tier=None, limit=DEFAULT_LIST_LIMIT, offset=0):
        """Return deterministic ordered escalation chain for one tenant."""
        tenant_id = _clean_tenant_id(tenant_id)
        channel_key = None
        if channel_label is not None:
            channel_key = _clean_label(channel_label, 'channel_label')[1]
        if min_tier is not None:
            min_tier = _clean_tier(min_tier)
        if max_tier is not None:
            max_tier = _clean_tier(max_tier)
        if (min_tier is not None and max_tier is not None
                and min_tier > max_tier):
            raise EscalationContactValidationError(
                'min_tier must not exceed max_tier')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if channel_key is not None:
            clauses.append('channel_key=?')
            params.append(channel_key)
        if min_tier is not None:
            clauses.append('tier>=?')
            params.append(min_tier)
        if max_tier is not None:
            clauses.append('tier<=?')
            params.append(max_tier)
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    'SELECT * FROM ' + CONTACTS_TABLE + ' WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY tier ASC, acknowledgement_timeout_minutes ASC,'
                    ' contact_id ASC LIMIT ? OFFSET ?',
                    params + [limit, offset]).fetchall()
            except sqlite3.Error:
                raise EscalationContactStorageError(
                    'Escalation contact registry storage unavailable') from None
            items = [self._public_contact(row) for row in rows]
            return {
                'tenant_id': tenant_id,
                'items': items,
                'count': len(items),
                'ordered_by': [
                    'tier ASC',
                    'acknowledgement_timeout_minutes ASC',
                    'contact_id ASC',
                ],
                'synthetic_only': True,
                'external_calls': 0,
            }

    chain = escalation_chain

    def list_events(self, tenant_id, *, contact_id=None, action=None,
                    limit=DEFAULT_LIST_LIMIT, offset=0):
        """List chronological own-tenant append-only contact events."""
        tenant_id = _clean_tenant_id(tenant_id)
        if contact_id is not None:
            contact_id = _clean_contact_id(contact_id)
        if action is not None:
            action = _validate_action(action)
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if contact_id is not None:
            clauses.append('contact_id=?')
            params.append(contact_id)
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
                raise EscalationContactStorageError(
                    'Escalation contact registry storage unavailable') from None
            return {'items': [self._event_record(row) for row in rows],
                    'count': len(rows)}

    list_history = list_events
    list_audit = list_events


EscalationContactRegistry = PilotEscalationContactRegistry
PilotEscalationContactStore = PilotEscalationContactRegistry
EscalationContactStore = PilotEscalationContactRegistry

__all__ = [
    'CONTACTS_TABLE',
    'CONTACT_ID_PATTERN',
    'CONTACT_ID_PREFIX',
    'DEFAULT_LIST_LIMIT',
    'DEFAULT_MAX_CONTACTS_PER_TENANT',
    'EVENTS_TABLE',
    'EVENT_ACTIONS',
    'EscalationContactConflictError',
    'EscalationContactError',
    'EscalationContactLimitError',
    'EscalationContactNotFoundError',
    'EscalationContactPIIError',
    'EscalationContactRegistry',
    'EscalationContactSecretError',
    'EscalationContactStorageError',
    'EscalationContactStore',
    'EscalationContactValidationError',
    'HARD_MAX_CONTACTS_PER_TENANT',
    'ID_ALLOCATION_ATTEMPTS',
    'LABEL_ONLY_NOTICE',
    'MAX_ACKNOWLEDGEMENT_TIMEOUT_MINUTES',
    'MAX_ACTOR_CHARS',
    'MAX_LABEL_CHARS',
    'MAX_LIST_LIMIT',
    'MAX_LIST_OFFSET',
    'MAX_TENANT_ID_LENGTH',
    'MAX_TIER',
    'MIN_ACKNOWLEDGEMENT_TIMEOUT_MINUTES',
    'MIN_TIER',
    'PilotEscalationContactRegistry',
    'PilotEscalationContactStore',
    'RECORD_SOURCE',
    'REDACTED',
]

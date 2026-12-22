"""Tenant-scoped central pilot agent audit mirror (A521, stdlib only).

Backend/pilot-gate module, not another registry. Audit of the five standalone
agent modules' audit/event APIs was read-only first (none edited here):
- ``pilot_signal_watcher.py``: ``EVENTS_TABLE='pilot_signal_watcher_events'``,
  events ``{event_id, tenant_id, signal_id, action, actor, at, detail}``,
  read via ``list_history``/``list_events``/``list_audit``.
- ``pilot_access_agent.py``: ``EVENTS_TABLE='pilot_access_agent_events'``,
  events ``{event_id, tenant_id, entity_type, entity_id, action, actor, at,
  detail}``, read via ``list_audit``/``list_events``/``list_history``.
- ``pilot_decision_briefs.py``: ``EVENTS_TABLE='pilot_decision_events'``,
  events ``{event_id, tenant_id, decision_id, action, actor, at, detail}``,
  read via ``list_events``.
- ``pilot_closure_predictor.py``: ``AUDIT_TABLE='pilot_closure_predictor_events'``,
  events ``{event_id, tenant_id, subject_id, action, actor, at, detail,
  record_source, external_calls}``, read via ``list_events``/``list_history``/
  ``list_audit``.
- ``pilot_supplier_chaser.py``: ``EVENTS_TABLE='pilot_supplier_chase_events'``,
  events ``{event_id, tenant_id, chase_id, action, actor, at, detail}``, read
  via ``list_events``/``list_audit``/``list_history``.

The central mirror ingests redacted events from those five module shapes (or
direct caller-supplied event fields) into ONE private SQLite table with a
per-tenant SHA-256 hash chain, append-only triggers, idempotent source-event
dedupe, cross-tenant query isolation, deterministic tenant-sequence ordering/
pagination and tamper detection. It does NOT edit the agent modules,
``mining_server.py``, OpenAPI, CLI, facade/runtime modules, frontend/UI/styles/
templates/website/dashboard_assets or sibling lanes.

Honesty/limits: local private SQLite hash chain + triggers only (not external
WORM/notarised audit/log shipping); caller-supplied synthetic events only; no
live network/provider/LLM/email/deployment calls; secrets/PII/free-text contact
details are redacted or rejected before storage. **NOT YET READY FOR PILOTS**
retained.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import threading
import time

from .tenant_auth import AUDIT_GENESIS, audit_entry_hash, prepare_private_sqlite
from .tenant_audit import REDACTED, sanitize_audit_detail

MIRROR_TABLE = 'pilot_tenant_audit_mirror'
SOURCE_MODULES = (
    'pilot_signal_watcher',
    'pilot_access_agent',
    'pilot_decision_briefs',
    'pilot_closure_predictor',
    'pilot_supplier_chaser',
)
SOURCE_ALIASES = {
    'watcher': 'pilot_signal_watcher',
    'signal_watcher': 'pilot_signal_watcher',
    'access': 'pilot_access_agent',
    'access_agent': 'pilot_access_agent',
    'decision': 'pilot_decision_briefs',
    'decision_briefs': 'pilot_decision_briefs',
    'predictor': 'pilot_closure_predictor',
    'closure_predictor': 'pilot_closure_predictor',
    'chaser': 'pilot_supplier_chaser',
    'supplier_chaser': 'pilot_supplier_chaser',
}
MAX_TENANT_ID_LENGTH = 200
MAX_ACTOR_LENGTH = 254
MAX_EVENT_ID_LENGTH = 128
MAX_ENTITY_ID_LENGTH = 200
MAX_ACTION_LENGTH = 64
DEFAULT_MAX_ENTRIES_PER_TENANT = 20000
HARD_MAX_ENTRIES_PER_TENANT = 50000
DEFAULT_MAX_DETAIL_CHARS = 4096
MIN_DETAIL_CHARS = 64
MAX_DETAIL_CHARS = 65536
MAX_DETAIL_STRING_CHARS = 512
DEFAULT_QUERY_LIMIT = 200
MAX_QUERY_LIMIT = 500
MAX_QUERY_OFFSET = 100000
MIRROR_GENESIS = AUDIT_GENESIS
MIRROR_NOTICE = (
    'Local per-tenant hash-chained mirror of caller-supplied synthetic agent '
    'audit events; not external WORM/notarised audit, no external calls, no '
    'real customer or operational claim.'
)

_ACTION_RE = re.compile(r'^[a-z][a-z0-9_.:-]{0,63}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|otp|bearer|'
    r'signature)\s*[:=])|'
    r'^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|'
    r'pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----|'
    r'\bwhsec_[A-Za-z0-9_]+'
)
_PII_TEXT = re.compile(
    r'(?i)(?:\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b|'
    r'\+\d[\d\s().\-]{7,}\d|\b0\d{2,3}[\s-]?\d{3}[\s-]?\d{3}\b|'
    r'\b\d{9,}\b|\b(?:https?|ftp)://\S+|'
    r'\b(?:email|e[_-]?mail|phone|mobile|contact|address)\s*[:=])'
)
_FREE_TEXT_PARTS = frozenset({
    'note', 'notes', 'body', 'text', 'message', 'comment', 'comments',
    'description', 'freeform', 'free_text', 'contact', 'email', 'e_mail',
    'phone', 'mobile', 'address', 'recipient', 'customer',
})
_PII_KEY = re.compile(
    r'(?i)(?:^|_)(?:email|e[_-]?mail|phone|mobile|contact|address)(?:$|_)'
)
_SENSITIVE_KEY = re.compile(
    r'(?i)(password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|'
    r'signature)'
)

_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {MIRROR_TABLE} (
    id INTEGER PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    tenant_seq INTEGER NOT NULL CHECK(tenant_seq >= 1),
    source_module TEXT NOT NULL CHECK(source_module IN (
        'pilot_signal_watcher', 'pilot_access_agent',
        'pilot_decision_briefs', 'pilot_closure_predictor',
        'pilot_supplier_chaser')),
    source_event_id TEXT NOT NULL,
    action TEXT NOT NULL,
    actor TEXT NOT NULL,
    event_at TEXT NOT NULL,
    mirrored_at TEXT NOT NULL,
    entity_id TEXT,
    detail_json TEXT NOT NULL,
    content_hash TEXT NOT NULL CHECK(length(content_hash) = 64),
    prev_hash TEXT NOT NULL CHECK(length(prev_hash) = 64),
    entry_hash TEXT NOT NULL CHECK(length(entry_hash) = 64),
    UNIQUE(tenant_id, tenant_seq),
    UNIQUE(tenant_id, source_module, source_event_id)
);
CREATE INDEX IF NOT EXISTS idx_pilot_tenant_audit_mirror_tenant
    ON {MIRROR_TABLE}(tenant_id, tenant_seq);
CREATE INDEX IF NOT EXISTS idx_pilot_tenant_audit_mirror_module
    ON {MIRROR_TABLE}(tenant_id, source_module, action, tenant_seq);
CREATE TRIGGER IF NOT EXISTS trg_pilot_tenant_audit_mirror_no_update
    BEFORE UPDATE ON {MIRROR_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot tenant audit mirror is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_pilot_tenant_audit_mirror_no_delete
    BEFORE DELETE ON {MIRROR_TABLE}
    BEGIN SELECT RAISE(ABORT, 'pilot tenant audit mirror is append-only'); END;
"""


class AuditMirrorError(ValueError):
    """Fixed secret-free audit mirror error base."""

    status = 400
    code = 'audit_mirror_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class AuditMirrorValidationError(AuditMirrorError):
    """Invalid caller input, event shape, detail or query value."""

    status = 422
    code = 'audit_mirror_validation_error'


class AuditMirrorConflictError(AuditMirrorError):
    """Same tenant/source event identity presented with different content."""

    status = 409
    code = 'audit_mirror_conflict'


class AuditMirrorLimitError(AuditMirrorError):
    """Per-tenant mirror entry quota reached."""

    status = 409
    code = 'audit_mirror_limit_error'


class AuditMirrorStorageError(AuditMirrorError):
    """Private mirror SQLite storage unavailable/closed."""

    status = 503
    code = 'audit_mirror_storage_unavailable'


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _is_sensitive_text(value):
    return bool(
        _SECRET_TEXT.search(value) or _PII_TEXT.search(value)
        or _SENSITIVE_KEY.search(value) or _PII_KEY.search(value)
    )


def _clean_tenant_id(tenant_id):
    if (not isinstance(tenant_id, str) or not tenant_id
            or len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)
            or not _valid_utf8(tenant_id)):
        raise AuditMirrorValidationError('tenant_id is invalid')
    if _is_sensitive_text(tenant_id):
        raise AuditMirrorValidationError(
            'tenant_id must not contain secret or personal data')
    return tenant_id


def _clean_source_module(value):
    if not isinstance(value, str) or not value:
        raise AuditMirrorValidationError('source_module is invalid')
    cleaned = SOURCE_ALIASES.get(value.strip().casefold(), value.strip())
    if cleaned not in SOURCE_MODULES:
        raise AuditMirrorValidationError(
            'source_module must be one of: ' + ', '.join(SOURCE_MODULES))
    return cleaned


def _clean_identifier(value, label, max_length):
    if isinstance(value, bool) or value is None:
        raise AuditMirrorValidationError(f'{label} is invalid')
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str):
        raise AuditMirrorValidationError(f'{label} is invalid')
    if _has_control(value) or not _valid_utf8(value):
        raise AuditMirrorValidationError(f'{label} is invalid')
    cleaned = value.strip()
    if (not cleaned or len(cleaned) > max_length
            or value != value.strip()):
        raise AuditMirrorValidationError(f'{label} is invalid')
    if _is_sensitive_text(cleaned):
        raise AuditMirrorValidationError(
            f'{label} must not contain secret or personal data')
    return cleaned


def _clean_action(action):
    if not isinstance(action, str):
        raise AuditMirrorValidationError('action is invalid')
    cleaned = action.strip()
    if (not cleaned or len(cleaned) > MAX_ACTION_LENGTH
            or _ACTION_RE.fullmatch(cleaned) is None):
        raise AuditMirrorValidationError('action is invalid')
    if _is_sensitive_text(cleaned):
        raise AuditMirrorValidationError(
            'action must not contain secret or personal data')
    return cleaned


def _clean_actor(actor):
    if actor is None:
        return 'system'
    if not isinstance(actor, str) or not _valid_utf8(actor) or _has_control(actor):
        raise AuditMirrorValidationError('actor is invalid')
    cleaned = actor.strip()
    if not cleaned or len(cleaned) > MAX_ACTOR_LENGTH:
        raise AuditMirrorValidationError('actor is invalid')
    try:
        sanitized = sanitize_audit_detail({'actor': cleaned})['actor']
    except (TypeError, ValueError):
        raise AuditMirrorValidationError('actor is invalid') from None
    if sanitized != cleaned:
        return REDACTED
    if _is_sensitive_text(cleaned):
        return REDACTED
    return cleaned


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise AuditMirrorValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise AuditMirrorValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise AuditMirrorValidationError(
                f'{label} must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise AuditMirrorValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise AuditMirrorValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    else:
        raise AuditMirrorValidationError(
            f'{label} must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise AuditMirrorValidationError(
            f'{label} must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise AuditMirrorValidationError(
            f'{label} must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _clean_limit_offset(limit, offset):
    if type(limit) is not int or not 1 <= limit <= MAX_QUERY_LIMIT:
        raise AuditMirrorValidationError(
            f'limit must be an integer from 1 to {MAX_QUERY_LIMIT}')
    if type(offset) is not int or not 0 <= offset <= MAX_QUERY_OFFSET:
        raise AuditMirrorValidationError(
            f'offset must be an integer from 0 to {MAX_QUERY_OFFSET}')
    return limit, offset


def _is_free_text_key(key):
    lower = key.casefold()
    if lower.startswith('has_'):
        return False
    return any(part in _FREE_TEXT_PARTS for part in lower.split('_'))


def _redact_free_text(value, depth=0):
    if depth > 6:
        raise AuditMirrorValidationError('detail is nested too deeply')
    if isinstance(value, dict):
        if len(value) > 100:
            raise AuditMirrorValidationError('detail has too many fields')
        cleaned = {}
        for key, item in value.items():
            if (not isinstance(key, str) or not key or len(key) > 100
                    or _has_control(key) or not _valid_utf8(key)):
                raise AuditMirrorValidationError('detail keys are invalid')
            if _is_free_text_key(key):
                cleaned[key] = REDACTED
            else:
                cleaned[key] = _redact_free_text(item, depth + 1)
        return cleaned
    if isinstance(value, (list, tuple)):
        if len(value) > 200:
            raise AuditMirrorValidationError('detail list is too long')
        return [_redact_free_text(item, depth + 1) for item in value]
    return value


def _bound_detail_strings(value, depth=0):
    if depth > 8:
        raise AuditMirrorValidationError('detail is nested too deeply')
    if isinstance(value, str):
        if len(value) > MAX_DETAIL_STRING_CHARS:
            raise AuditMirrorValidationError('detail contains oversized text')
        return value
    if isinstance(value, dict):
        return {key: _bound_detail_strings(item, depth + 1)
                for key, item in value.items()}
    if isinstance(value, list):
        return [_bound_detail_strings(item, depth + 1) for item in value]
    return value


def sanitize_mirror_detail(detail, *, max_chars=DEFAULT_MAX_DETAIL_CHARS):
    """Redact free text/secret/PII keys+values and return canonical JSON."""
    if detail is None:
        detail = {}
    if not isinstance(detail, dict):
        raise AuditMirrorValidationError('detail must be an object')
    try:
        cleaned = _redact_free_text(detail)
        cleaned = sanitize_audit_detail(cleaned)
        cleaned = _bound_detail_strings(cleaned)
        encoded = json.dumps(
            cleaned, sort_keys=True, separators=(',', ':'),
            ensure_ascii=False, allow_nan=False)
    except AuditMirrorError:
        raise
    except (TypeError, ValueError, OverflowError):
        raise AuditMirrorValidationError(
            'detail must contain finite JSON-safe values') from None
    if len(encoded) > max_chars:
        raise AuditMirrorValidationError('detail is too large')
    return cleaned, encoded


def _content_hash(tenant_id, source_module, source_event_id, action, actor,
                  event_at, entity_id, detail_json):
    payload = json.dumps({
        'tenant_id': tenant_id,
        'source_module': source_module,
        'source_event_id': source_event_id,
        'action': action,
        'actor': actor,
        'event_at': event_at,
        'entity_id': entity_id,
        'detail_json': detail_json,
    }, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
        allow_nan=False)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _event_entity_id(event):
    if 'entity_id' in event and event.get('entity_id') is not None:
        return event.get('entity_id')
    for key in ('signal_id', 'decision_id', 'subject_id', 'chase_id'):
        if event.get(key) is not None:
            return event.get(key)
    return None


class PilotTenantAuditMirror:
    """Per-tenant append-only, hash-chained central agent audit mirror."""

    def __init__(self, path, *, now=None,
                 max_entries_per_tenant=DEFAULT_MAX_ENTRIES_PER_TENANT,
                 max_detail_chars=DEFAULT_MAX_DETAIL_CHARS):
        if (type(max_entries_per_tenant) is not int
                or not 1 <= max_entries_per_tenant
                <= HARD_MAX_ENTRIES_PER_TENANT):
            raise ValueError(
                'max_entries_per_tenant must be an integer from 1 to '
                f'{HARD_MAX_ENTRIES_PER_TENANT}')
        if (type(max_detail_chars) is not int
                or not MIN_DETAIL_CHARS <= max_detail_chars <= MAX_DETAIL_CHARS):
            raise ValueError(
                'max_detail_chars must be an integer from '
                f'{MIN_DETAIL_CHARS} to {MAX_DETAIL_CHARS}')
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise ValueError('now must be callable')
        self.max_entries_per_tenant = max_entries_per_tenant
        self.max_detail_chars = max_detail_chars
        self._lock = threading.RLock()
        self._closed = False
        self._db = None
        try:
            if not self._memory:
                prepare_private_sqlite(self.path)
            self._db = sqlite3.connect(
                ':memory:' if self._memory else str(self.path), timeout=5,
                check_same_thread=False)
            if not self._memory:
                os.chmod(self.path, 0o600)
            self._db.row_factory = sqlite3.Row
            self._db.execute('PRAGMA busy_timeout=5000')
            with self._lock:
                self._db.executescript(_SCHEMA_SQL)
                self._db.commit()
        except (OSError, ValueError, sqlite3.Error):
            try:
                if self._db is not None:
                    self._db.close()
            except Exception:
                pass
            raise AuditMirrorStorageError(
                'Audit mirror storage unavailable') from None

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
            raise AuditMirrorStorageError('Audit mirror storage unavailable')

    def _clock_instant(self):
        try:
            return _coerce_instant(self._now(), 'Audit mirror clock')
        except AuditMirrorError:
            raise AuditMirrorValidationError(
                'Audit mirror clock is invalid') from None
        except Exception:
            raise AuditMirrorValidationError(
                'Audit mirror clock is invalid') from None

    def _resolve_instant(self, value, label):
        if value is None:
            return self._clock_instant()
        return _coerce_instant(value, label)

    def _rollback_quietly(self):
        try:
            if self._db is not None:
                self._db.rollback()
        except sqlite3.Error:
            pass

    @staticmethod
    def _fields(row_id, tenant_seq, tenant_id, mirrored_at, source_module,
                source_event_id, action, actor, event_at, entity_id,
                detail_json, content_hash):
        return [row_id, tenant_seq, tenant_id, mirrored_at, source_module,
                source_event_id, action, actor, event_at, entity_id,
                detail_json, content_hash]

    def _public_row(self, row):
        try:
            detail = json.loads(row['detail_json'])
        except (TypeError, ValueError):
            raise AuditMirrorStorageError(
                'Audit mirror storage unavailable') from None
        if not isinstance(detail, dict):
            raise AuditMirrorStorageError(
                'Audit mirror storage unavailable')
        return {
            'mirror_id': int(row['id']),
            'tenant_id': row['tenant_id'],
            'tenant_seq': int(row['tenant_seq']),
            'source_module': row['source_module'],
            'source_event_id': row['source_event_id'],
            'action': row['action'],
            'actor': row['actor'],
            'event_at': row['event_at'],
            'mirrored_at': row['mirrored_at'],
            'entity_id': row['entity_id'],
            'detail': detail,
            'content_hash': row['content_hash'],
            'prev_hash': row['prev_hash'],
            'entry_hash': row['entry_hash'],
            'local_hash_chain': True,
            'synthetic_only': True,
            'external_calls': 0,
            'notice': MIRROR_NOTICE,
        }

    def _append_normalized(self, tenant_id, source_module, source_event_id,
                           action, actor, event_at, entity_id, detail):
        cleaned_detail, detail_json = sanitize_mirror_detail(
            detail, max_chars=self.max_detail_chars)
        content_hash = _content_hash(
            tenant_id, source_module, source_event_id, action, actor,
            event_at, entity_id, detail_json)
        with self._lock:
            self._require_open()
            now = self._clock_instant()
            mirrored_at = _iso(now)
            try:
                self._db.execute('BEGIN IMMEDIATE')
                existing = self._db.execute(
                    f'SELECT * FROM {MIRROR_TABLE}'
                    ' WHERE tenant_id=? AND source_module=?'
                    ' AND source_event_id=?',
                    (tenant_id, source_module, source_event_id)).fetchone()
                if existing is not None:
                    if existing['content_hash'] != content_hash:
                        self._rollback_quietly()
                        raise AuditMirrorConflictError(
                            'Source event already mirrored with different content')
                    self._db.commit()
                    return self._public_row(existing)
                count = self._db.execute(
                    f'SELECT COUNT(*) FROM {MIRROR_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()[0]
                if int(count) >= self.max_entries_per_tenant:
                    self._rollback_quietly()
                    raise AuditMirrorLimitError(
                        'Per-tenant audit mirror entry limit reached')
                last_tenant = self._db.execute(
                    f'SELECT tenant_seq, entry_hash FROM {MIRROR_TABLE}'
                    ' WHERE tenant_id=? ORDER BY tenant_seq DESC LIMIT 1',
                    (tenant_id,)).fetchone()
                tenant_seq = (
                    int(last_tenant['tenant_seq']) + 1
                    if last_tenant is not None else 1)
                prev_hash = (
                    last_tenant['entry_hash']
                    if last_tenant is not None else MIRROR_GENESIS)
                last_global = self._db.execute(
                    f'SELECT id FROM {MIRROR_TABLE}'
                    ' ORDER BY id DESC LIMIT 1').fetchone()
                row_id = (
                    int(last_global['id']) + 1
                    if last_global is not None else 1)
                fields = self._fields(
                    row_id, tenant_seq, tenant_id, mirrored_at, source_module,
                    source_event_id, action, actor, event_at, entity_id,
                    detail_json, content_hash)
                entry_hash = audit_entry_hash(prev_hash, fields)
                self._db.execute(
                    f'INSERT INTO {MIRROR_TABLE}('
                    'id, tenant_id, tenant_seq, source_module,'
                    ' source_event_id, action, actor, event_at, mirrored_at,'
                    ' entity_id, detail_json, content_hash, prev_hash,'
                    ' entry_hash) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (row_id, tenant_id, tenant_seq, source_module,
                     source_event_id, action, actor, event_at, mirrored_at,
                     entity_id, detail_json, content_hash, prev_hash,
                     entry_hash))
                row = self._db.execute(
                    f'SELECT * FROM {MIRROR_TABLE} WHERE id=?',
                    (row_id,)).fetchone()
                self._db.commit()
            except AuditMirrorError:
                self._rollback_quietly()
                raise
            except sqlite3.Error:
                self._rollback_quietly()
                raise AuditMirrorStorageError(
                    'Audit mirror storage unavailable') from None
            return self._public_row(row)

    def append_event(self, tenant_id, *, source_module, source_event_id,
                     action, actor=None, at=None, entity_id=None,
                     detail=None):
        """Append one explicit mirror event (idempotent by source identity)."""
        tenant_id = _clean_tenant_id(tenant_id)
        source_module = _clean_source_module(source_module)
        source_event_id = _clean_identifier(
            source_event_id, 'source_event_id', MAX_EVENT_ID_LENGTH)
        action = _clean_action(action)
        actor = _clean_actor(actor)
        event_at = _iso(self._resolve_instant(at, 'at'))
        if entity_id is not None:
            entity_id = _clean_identifier(
                entity_id, 'entity_id', MAX_ENTITY_ID_LENGTH)
        return self._append_normalized(
            tenant_id, source_module, source_event_id, action, actor,
            event_at, entity_id, detail)

    def ingest_event(self, tenant_id, event, *, source_module=None):
        """Ingest one event dict from a supported agent module shape."""
        tenant_id = _clean_tenant_id(tenant_id)
        if not isinstance(event, dict):
            raise AuditMirrorValidationError('event must be an object')
        if 'tenant_id' in event and event.get('tenant_id') is not None:
            event_tenant = _clean_tenant_id(event.get('tenant_id'))
            if event_tenant != tenant_id:
                raise AuditMirrorValidationError(
                    'event tenant_id does not match target tenant')
        module = source_module if source_module is not None else (
            event.get('source_module'))
        if module is None:
            raise AuditMirrorValidationError('source_module is required')
        module = _clean_source_module(module)
        if 'event_id' not in event:
            raise AuditMirrorValidationError('event_id is required')
        source_event_id = _clean_identifier(
            event.get('event_id'), 'event_id', MAX_EVENT_ID_LENGTH)
        action = _clean_action(event.get('action'))
        actor = _clean_actor(event.get('actor', 'system'))
        at_value = event.get('at')
        event_at = _iso(self._resolve_instant(at_value, 'event at'))
        raw_entity = _event_entity_id(event)
        entity_id = None
        if raw_entity is not None:
            entity_id = _clean_identifier(
                raw_entity, 'entity_id', MAX_ENTITY_ID_LENGTH)
        detail = event.get('detail')
        if detail is not None and not isinstance(detail, dict):
            raise AuditMirrorValidationError('event detail must be an object')
        return self._append_normalized(
            tenant_id, module, source_event_id, action, actor, event_at,
            entity_id, detail)

    def get_entry(self, tenant_id, mirror_id):
        """Return one own-tenant entry or None for missing/foreign id."""
        tenant_id = _clean_tenant_id(tenant_id)
        if type(mirror_id) is not int or mirror_id < 1:
            raise AuditMirrorValidationError('mirror_id is invalid')
        with self._lock:
            self._require_open()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {MIRROR_TABLE}'
                    ' WHERE tenant_id=? AND id=?',
                    (tenant_id, mirror_id)).fetchone()
            except sqlite3.Error:
                raise AuditMirrorStorageError(
                    'Audit mirror storage unavailable') from None
            return None if row is None else self._public_row(row)

    def get_source_event(self, tenant_id, source_module, source_event_id):
        """Return own-tenant entry for module/source id or None."""
        tenant_id = _clean_tenant_id(tenant_id)
        source_module = _clean_source_module(source_module)
        source_event_id = _clean_identifier(
            source_event_id, 'source_event_id', MAX_EVENT_ID_LENGTH)
        with self._lock:
            self._require_open()
            try:
                row = self._db.execute(
                    f'SELECT * FROM {MIRROR_TABLE}'
                    ' WHERE tenant_id=? AND source_module=?'
                    ' AND source_event_id=?',
                    (tenant_id, source_module, source_event_id)).fetchone()
            except sqlite3.Error:
                raise AuditMirrorStorageError(
                    'Audit mirror storage unavailable') from None
            return None if row is None else self._public_row(row)

    def count_entries(self, tenant_id):
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            try:
                return int(self._db.execute(
                    f'SELECT COUNT(*) FROM {MIRROR_TABLE}'
                    ' WHERE tenant_id=?', (tenant_id,)).fetchone()[0])
            except sqlite3.Error:
                raise AuditMirrorStorageError(
                    'Audit mirror storage unavailable') from None

    def list_events(self, tenant_id, *, source_module=None, action=None,
                    since=None, until=None, limit=DEFAULT_QUERY_LIMIT,
                    offset=0):
        """Chronological own-tenant entries (tenant_seq ASC, paginated)."""
        tenant_id = _clean_tenant_id(tenant_id)
        if source_module is not None:
            source_module = _clean_source_module(source_module)
        if action is not None:
            action = _clean_action(action)
        since_iso = (
            _iso(_coerce_instant(since, 'since')) if since is not None else None)
        until_iso = (
            _iso(_coerce_instant(until, 'until')) if until is not None else None)
        if since_iso is not None and until_iso is not None and since_iso > until_iso:
            raise AuditMirrorValidationError('since must not be after until')
        limit, offset = _clean_limit_offset(limit, offset)
        clauses = ['tenant_id=?']
        params = [tenant_id]
        if source_module is not None:
            clauses.append('source_module=?')
            params.append(source_module)
        if action is not None:
            clauses.append('action=?')
            params.append(action)
        if since_iso is not None:
            clauses.append('event_at>=?')
            params.append(since_iso)
        if until_iso is not None:
            clauses.append('event_at<=?')
            params.append(until_iso)
        with self._lock:
            self._require_open()
            try:
                total = int(self._db.execute(
                    f'SELECT COUNT(*) FROM {MIRROR_TABLE} WHERE '
                    + ' AND '.join(clauses), tuple(params)).fetchone()[0])
                rows = self._db.execute(
                    f'SELECT * FROM {MIRROR_TABLE} WHERE '
                    + ' AND '.join(clauses)
                    + ' ORDER BY tenant_seq ASC LIMIT ? OFFSET ?',
                    (*params, limit, offset)).fetchall()
            except sqlite3.Error:
                raise AuditMirrorStorageError(
                    'Audit mirror storage unavailable') from None
            items = [self._public_row(row) for row in rows]
        return {
            'tenant_id': tenant_id,
            'items': items,
            'count': len(items),
            'total': total,
            'limit': limit,
            'offset': offset,
            'order': 'tenant_seq_asc',
            'append_only': True,
            'local_hash_chain': True,
            'synthetic_only': True,
            'external_calls': 0,
            'notice': MIRROR_NOTICE,
        }

    query = list_events
    list_history = list_events
    list_audit = list_events

    def latest_hash(self, tenant_id):
        tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            try:
                row = self._db.execute(
                    f'SELECT entry_hash FROM {MIRROR_TABLE}'
                    ' WHERE tenant_id=? ORDER BY tenant_seq DESC LIMIT 1',
                    (tenant_id,)).fetchone()
            except sqlite3.Error:
                raise AuditMirrorStorageError(
                    'Audit mirror storage unavailable') from None
            return None if row is None else row['entry_hash']

    def _verify_tenant_rows(self, tenant_id, rows):
        prev = MIRROR_GENESIS
        checked = 0
        for expected_seq, row in enumerate(rows, start=1):
            checked += 1
            if int(row['tenant_seq']) != expected_seq:
                return {
                    'ok': False, 'checked': checked - 1,
                    'broken_at': int(row['tenant_seq']),
                    'reason': 'sequence_gap', 'tenant_id': tenant_id,
                }
            if row['prev_hash'] != prev:
                return {
                    'ok': False, 'checked': checked - 1,
                    'broken_at': int(row['tenant_seq']),
                    'reason': 'prev_hash_mismatch', 'tenant_id': tenant_id,
                }
            fields = self._fields(
                int(row['id']), int(row['tenant_seq']), row['tenant_id'],
                row['mirrored_at'], row['source_module'],
                row['source_event_id'], row['action'], row['actor'],
                row['event_at'], row['entity_id'], row['detail_json'],
                row['content_hash'])
            if audit_entry_hash(prev, fields) != row['entry_hash']:
                return {
                    'ok': False, 'checked': checked - 1,
                    'broken_at': int(row['tenant_seq']),
                    'reason': 'hash_mismatch', 'tenant_id': tenant_id,
                }
            prev = row['entry_hash']
        return {
            'ok': True, 'checked': checked, 'broken_at': None,
            'reason': None, 'tenant_id': tenant_id,
        }

    def verify_chain(self, tenant_id=None):
        """Verify own-tenant chain (or all tenants explicitly) hash/link."""
        if tenant_id is not None:
            tenant_id = _clean_tenant_id(tenant_id)
        with self._lock:
            self._require_open()
            try:
                if tenant_id is not None:
                    rows = self._db.execute(
                        f'SELECT * FROM {MIRROR_TABLE}'
                        ' WHERE tenant_id=? ORDER BY tenant_seq ASC',
                        (tenant_id,)).fetchall()
                    return self._verify_tenant_rows(tenant_id, rows)
                tenant_rows = self._db.execute(
                    f'SELECT DISTINCT tenant_id FROM {MIRROR_TABLE}'
                    ' ORDER BY tenant_id ASC').fetchall()
                total = 0
                checked_tenants = 0
                for entry in tenant_rows:
                    name = entry['tenant_id']
                    rows = self._db.execute(
                        f'SELECT * FROM {MIRROR_TABLE}'
                        ' WHERE tenant_id=? ORDER BY tenant_seq ASC',
                        (name,)).fetchall()
                    result = self._verify_tenant_rows(name, rows)
                    total += max(0, int(result['checked']))
                    checked_tenants += 1
                    if not result['ok']:
                        return {
                            'ok': False,
                            'checked': total,
                            'broken_at': {
                                'tenant_id': name,
                                'tenant_seq': result['broken_at'],
                            },
                            'reason': result['reason'],
                            'tenants_checked': checked_tenants,
                        }
                return {
                    'ok': True,
                    'checked': total,
                    'broken_at': None,
                    'reason': None,
                    'tenants_checked': checked_tenants,
                }
            except sqlite3.Error:
                raise AuditMirrorStorageError(
                    'Audit mirror storage unavailable') from None


PilotTenantAuditMirrorStore = PilotTenantAuditMirror
TenantAuditMirror = PilotTenantAuditMirror
PilotAgentAuditMirror = PilotTenantAuditMirror
TenantAgentAuditMirror = PilotTenantAuditMirror

__all__ = [
    'MIRROR_TABLE', 'SOURCE_MODULES', 'SOURCE_ALIASES', 'MIRROR_GENESIS',
    'MIRROR_NOTICE', 'DEFAULT_MAX_ENTRIES_PER_TENANT',
    'HARD_MAX_ENTRIES_PER_TENANT', 'DEFAULT_MAX_DETAIL_CHARS',
    'MAX_DETAIL_STRING_CHARS', 'DEFAULT_QUERY_LIMIT', 'MAX_QUERY_LIMIT',
    'MAX_QUERY_OFFSET', 'AuditMirrorError', 'AuditMirrorValidationError',
    'AuditMirrorConflictError', 'AuditMirrorLimitError',
    'AuditMirrorStorageError', 'sanitize_mirror_detail',
    'PilotTenantAuditMirror', 'PilotTenantAuditMirrorStore',
    'TenantAuditMirror', 'PilotAgentAuditMirror', 'TenantAgentAuditMirror',
]

"""Tenant data export and deletion lifecycle for the five agent stores (A526).

Backend/pilot-gate privacy module, not another registry. Read-only audit of the
five agent modules, agent facade/health and audit-mirror store layouts (none
edited here):
- ``pilot_signal_watcher.py``: ``pilot_signal_watcher_signals``,
  ``pilot_signal_watcher_events`` (both tenant_id-scoped, append/no-delete
  SQLite triggers).
- ``pilot_access_agent.py``: rules, route_readiness, operating_conditions,
  clearances, permit_packs, pack_documents and events tables (tenant_id on all,
  no-delete/update triggers).
- ``pilot_decision_briefs.py``: decision briefs, outcomes, savings ledger and
  events tables (tenant_id on all, no-delete/immutability triggers).
- ``pilot_closure_predictor.py``: closure events, predictions, outcomes and
  predictor audit events tables (tenant_id on all, no-delete/update triggers).
- ``pilot_supplier_chaser.py``: chase items, drafts, responses and events
  tables (tenant_id on all, no-delete/update triggers).
- ``pilot_agent_facade.py`` / ``pilot_agent_health.py`` read those same five
  table sets; they own no separate tenant data tables. ``pilot_agent_runtime``
  tables are not tenant_id-scoped and are outside this five-agent scope.
- ``pilot_tenant_audit_mirror.py``: ``pilot_tenant_audit_mirror`` table with
  per-tenant ``tenant_seq`` SHA-256 hash chain and append-only triggers.

This module exports only the requesting tenant's rows from the five stores in a
deterministic secret-free bundle (free-text/contact/PII/secret fields redacted,
modelled/synthetic labels retained, no paths or raw exceptions), deletes only
that tenant's rows across all five stores (plus the audit mirror if present),
restores every module trigger transactionally, records an explicit durable
audit-mirror tombstone (previous head hash + count + deletion counts + hash),
and fails closed per store with fixed secret-free reason codes when a store is
missing/corrupt/schema-invalid. No network/LLM/provider/email/deployment calls;
synthetic seeded stores only. **NOT YET READY FOR PILOTS** retained.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from . import pilot_access_agent as access
from . import pilot_closure_predictor as predictor
from . import pilot_decision_briefs as decisions
from . import pilot_signal_watcher as watcher
from . import pilot_supplier_chaser as chaser
from .pilot_tenant_audit_mirror import MIRROR_GENESIS, MIRROR_TABLE
from .tenant_audit import REDACTED, sanitize_audit_detail

EXPORT_FORMAT = 'atlasiq-pilot-tenant-export'
EXPORT_VERSION = 1
TOMBSTONE_TABLE = 'pilot_tenant_data_lifecycle_tombstones'
TOMBSTONE_ID_PREFIX = 'tdl_'
TOMBSTONE_ID_PATTERN = r'^tdl_[0-9a-f]{24}$'
MAX_TENANT_ID_LENGTH = 200
MAX_TENANT_ID_CHARS = 200
REASON_STORE_MISSING = 'store_missing'
REASON_STORE_CORRUPT = 'store_corrupt'
REASON_STORE_UNREADABLE = 'store_unreadable'
REASON_TABLES_MISSING = 'store_tables_missing'
REASON_SCHEMA_INVALID = 'store_schema_invalid'
REASON_MIRROR_CHAIN_BROKEN = 'audit_mirror_chain_broken'
REASON_MIRROR_SCHEMA_INVALID = 'audit_mirror_schema_invalid'
REASON_TRIGGER_RESTORE = 'trigger_restore_failed'
LIFECYCLE_NOTICE = (
    'Caller-supplied synthetic/modelled tenant data only; export redacts '
    'secret/PII/free-text contact fields; deletion removes only this tenant '
    'from the five agent stores and tombstones the audit-mirror chain head; '
    'local SQLite only, no external calls or legal compliance claim.'
)
MIRROR_LIMIT_NOTICE = (
    'Deleting a tenant removes its audit-mirror rows and records an explicit '
    'lifecycle tombstone with the previous head hash and entry count; the '
    'remaining per-tenant chain starts empty, so the local chain alone cannot '
    'prove full-chain deletion without the tombstone/external anchor.'
)

STORE_TABLES = {
    'pilot_signal_watcher': (
        watcher.SIGNALS_TABLE, watcher.EVENTS_TABLE,
    ),
    'pilot_access_agent': (
        access.RULES_TABLE, access.ROUTE_READINESS_TABLE,
        access.CONDITIONS_TABLE, access.CLEARANCES_TABLE,
        access.PACKS_TABLE, access.PACK_DOCUMENTS_TABLE,
        access.EVENTS_TABLE,
    ),
    'pilot_decision_briefs': (
        decisions.DECISIONS_TABLE, decisions.OUTCOMES_TABLE,
        decisions.LEDGER_TABLE, decisions.EVENTS_TABLE,
    ),
    'pilot_closure_predictor': (
        predictor.EVENTS_TABLE, predictor.PREDICTIONS_TABLE,
        predictor.OUTCOMES_TABLE, predictor.AUDIT_TABLE,
    ),
    'pilot_supplier_chaser': (
        chaser.ITEMS_TABLE, chaser.DRAFTS_TABLE, chaser.RESPONSES_TABLE,
        chaser.EVENTS_TABLE,
    ),
}
STORE_NAMES = tuple(STORE_TABLES)
MIRROR_COLUMNS = (
    'id', 'tenant_id', 'tenant_seq', 'source_module', 'source_event_id',
    'action', 'actor', 'event_at', 'mirrored_at', 'entity_id', 'detail_json',
    'content_hash', 'prev_hash', 'entry_hash',
)
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|'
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
_SENSITIVE_KEY = re.compile(
    r'(?i)(password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|'
    r'signature)'
)
_PII_KEY = re.compile(
    r'(?i)(?:^|_)(?:email|e[_-]?mail|phone|mobile|contact|address)(?:$|_)'
)


class TenantDataLifecycleError(ValueError):
    """Fixed, secret-free tenant data lifecycle error."""

    status = 400
    code = 'tenant_data_lifecycle_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class TenantDataLifecycleValidationError(TenantDataLifecycleError):
    status = 422
    code = 'tenant_data_lifecycle_validation_error'


class TenantDataLifecycleStorageError(TenantDataLifecycleError):
    status = 503
    code = 'tenant_data_lifecycle_storage_unavailable'


def _valid_utf8(value):
    try:
        value.encode('utf-8')
        return True
    except UnicodeError:
        return False


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _is_free_text_key(key):
    lower = key.casefold()
    if lower.startswith('has_'):
        return False
    return any(part in _FREE_TEXT_PARTS for part in lower.split('_'))


def _is_sensitive_key(key):
    return bool(
        _SENSITIVE_KEY.search(key) or _PII_KEY.search(key)
        or _is_free_text_key(key)
    )


def _contains_sensitive(value):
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
            or not _valid_utf8(tenant_id)
            or _contains_sensitive(tenant_id)):
        raise TenantDataLifecycleValidationError('tenant_id is invalid')
    return tenant_id


def _coerce_instant(value, label=None):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise TenantDataLifecycleValidationError(
                'time must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise TenantDataLifecycleValidationError(
                'time must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise TenantDataLifecycleValidationError(
                'time must be a timezone-aware timestamp') from None
        if not math.isfinite(number):
            raise TenantDataLifecycleValidationError(
                'time must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise TenantDataLifecycleValidationError(
                'time must be a timezone-aware timestamp') from None
    else:
        raise TenantDataLifecycleValidationError(
            'time must be a timezone-aware timestamp')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise TenantDataLifecycleValidationError(
            'time must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise TenantDataLifecycleValidationError(
            'time must be a timezone-aware timestamp') from None


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _redact_value(value, *, key=None, depth=0):
    if depth > 6:
        return REDACTED
    if key is not None and _is_sensitive_key(key):
        return REDACTED
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith('{') or stripped.startswith('['):
            try:
                parsed = json.loads(value)
            except (ValueError, TypeError):
                parsed = None
            if isinstance(parsed, (dict, list)):
                cleaned = _redact_value(parsed, depth=depth + 1)
                try:
                    return json.dumps(
                        cleaned, sort_keys=True, separators=(',', ':'),
                        ensure_ascii=False, allow_nan=False)
                except (TypeError, ValueError):
                    return REDACTED
        try:
            sanitized = sanitize_audit_detail({'value': value})['value']
        except (TypeError, ValueError):
            return REDACTED
        if sanitized != value or _contains_sensitive(value):
            return REDACTED
        return value
    if isinstance(value, dict):
        if len(value) > 100:
            return REDACTED
        cleaned = {}
        for item_key, item in value.items():
            if not isinstance(item_key, str):
                continue
            cleaned[item_key] = _redact_value(
                item, key=item_key, depth=depth + 1)
        return cleaned
    if isinstance(value, (list, tuple)):
        if len(value) > 200:
            return REDACTED
        return [_redact_value(item, depth=depth + 1) for item in value]
    return REDACTED


def _sanitize_cell(column, value):
    return _redact_value(value, key=column)


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
        allow_nan=False)


def _mirror_fields(row_id, tenant_seq, tenant_id, mirrored_at, source_module,
                   source_event_id, action, actor, event_at, entity_id,
                   detail_json, content_hash):
    return [row_id, tenant_seq, tenant_id, mirrored_at, source_module,
            source_event_id, action, actor, event_at, entity_id,
            detail_json, content_hash]


def _verify_mirror_rows(rows):
    prev = MIRROR_GENESIS
    for expected_seq, row in enumerate(rows, start=1):
        try:
            if int(row['tenant_seq']) != expected_seq:
                return False
            if row['prev_hash'] != prev:
                return False
            fields = _mirror_fields(
                int(row['id']), int(row['tenant_seq']), row['tenant_id'],
                row['mirrored_at'], row['source_module'],
                row['source_event_id'], row['action'], row['actor'],
                row['event_at'], row['entity_id'], row['detail_json'],
                row['content_hash'])
            from .tenant_auth import audit_entry_hash
            if audit_entry_hash(prev, fields) != row['entry_hash']:
                return False
            prev = row['entry_hash']
        except (TypeError, ValueError, KeyError, IndexError):
            return False
    return True


class PilotTenantDataLifecycle:
    """Own-tenant export and transactional deletion for five agent stores."""

    def __init__(self, path, *, now=None, id_generator=None):
        self.path = Path(path)
        self._now = time.time if now is None else now
        if not callable(self._now):
            raise ValueError('now must be callable')
        self._id_generator = id_generator
        if id_generator is not None and not callable(id_generator):
            raise ValueError('id_generator must be callable')
        self._lock = threading.RLock()

    def _clock_instant(self):
        try:
            return _coerce_instant(self._now())
        except TenantDataLifecycleError:
            raise TenantDataLifecycleValidationError(
                'Audit clock is invalid') from None
        except Exception:
            raise TenantDataLifecycleValidationError(
                'Audit clock is invalid') from None

    def _resolve_at(self, at):
        return self._clock_instant() if at is None else _coerce_instant(at)

    def _path_reason(self):
        try:
            if self.path.is_symlink():
                return REASON_STORE_UNREADABLE
            if not self.path.exists():
                return REASON_STORE_MISSING
            if not self.path.is_file():
                return REASON_STORE_UNREADABLE
            return None
        except OSError:
            return REASON_STORE_UNREADABLE

    def _connect(self, *, readonly):
        if readonly:
            uri = self.path.resolve().as_uri() + '?mode=ro'
            return sqlite3.connect(uri, uri=True, timeout=5,
                                   check_same_thread=False)
        uri = self.path.resolve().as_uri() + '?mode=rw'
        return sqlite3.connect(uri, uri=True, timeout=5,
                               check_same_thread=False)

    def _store_errors(self, reason):
        return [{'store': name, 'reason': reason} for name in STORE_NAMES]

    def _inspect_schema(self, conn, *, include_mirror=True):
        """Return per-store table lists/errors without reading tenant rows."""
        tables = {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")
        }
        store_info = {}
        errors = []
        for store, expected in STORE_TABLES.items():
            missing = [name for name in expected if name not in tables]
            if missing:
                store_info[store] = {
                    'status': 'error', 'reason': REASON_TABLES_MISSING,
                    'tables': (),
                }
                errors.append({'store': store,
                               'reason': REASON_TABLES_MISSING})
                continue
            bad_columns = False
            for name in expected:
                cols = [row[1] for row in conn.execute(
                    f'PRAGMA table_info("{name}")')]
                if 'tenant_id' not in cols:
                    bad_columns = True
                    break
            if bad_columns:
                store_info[store] = {
                    'status': 'error', 'reason': REASON_SCHEMA_INVALID,
                    'tables': (),
                }
                errors.append({'store': store,
                               'reason': REASON_SCHEMA_INVALID})
            else:
                store_info[store] = {
                    'status': 'ok', 'tables': expected,
                }
        mirror_info = {'status': 'not_present'}
        if include_mirror:
            if MIRROR_TABLE not in tables:
                mirror_info = {'status': 'not_present'}
            else:
                cols = {row[1] for row in conn.execute(
                    f'PRAGMA table_info("{MIRROR_TABLE}")')}
                if not set(MIRROR_COLUMNS) <= cols:
                    mirror_info = {
                        'status': 'error',
                        'reason': REASON_MIRROR_SCHEMA_INVALID,
                    }
                    errors.append({
                        'store': 'audit_mirror',
                        'reason': REASON_MIRROR_SCHEMA_INVALID,
                    })
                else:
                    mirror_info = {'status': 'ok'}
        return store_info, mirror_info, errors

    def export_tenant(self, tenant_id, *, at=None):
        """Return deterministic secret-free own-tenant bundle or errors."""
        tenant_id = _clean_tenant_id(tenant_id)
        moment = self._resolve_at(at)
        generated_at = _iso(moment)
        reason = self._path_reason()
        if reason is not None:
            errors = self._store_errors(reason)
            return {
                'format': EXPORT_FORMAT,
                'version': EXPORT_VERSION,
                'tenant_id': tenant_id,
                'generated_at': generated_at,
                'ok': False,
                'data_basis': 'caller_supplied_synthetic_modelled',
                'modelled_or_synthetic_only': True,
                'external_calls': 0,
                'notice': LIFECYCLE_NOTICE,
                'stores': {
                    store: {'status': 'error', 'reason': reason,
                            'record_count': None, 'tables': {}}
                    for store in STORE_NAMES
                },
                'audit_mirror': {
                    'status': 'error', 'reason': reason,
                    'entry_count': None, 'entries': [], 'chain_ok': False,
                },
                'tombstone': None,
                'errors': errors,
                'bundle_sha256': None,
            }
        conn = None
        try:
            conn = self._connect(readonly=True)
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA query_only=ON')
            store_info, mirror_info, errors = self._inspect_schema(conn)
            stores = {}
            for store in STORE_NAMES:
                info = store_info[store]
                if info['status'] != 'ok':
                    stores[store] = {
                        'status': 'error',
                        'reason': info['reason'],
                        'record_count': None,
                        'tables': {},
                    }
                    continue
                table_data = {}
                total = 0
                for table in info['tables']:
                    columns = [row[1] for row in conn.execute(
                        f'PRAGMA table_info("{table}")')]
                    rows = conn.execute(
                        f'SELECT * FROM "{table}" WHERE tenant_id=? '
                        'ORDER BY rowid ASC', (tenant_id,)).fetchall()
                    cleaned_rows = []
                    for row in rows:
                        cleaned_rows.append({
                            column: _sanitize_cell(column, row[column])
                            for column in columns
                        })
                    table_data[table] = cleaned_rows
                    total += len(cleaned_rows)
                stores[store] = {
                    'status': 'ok',
                    'record_count': total,
                    'tables': table_data,
                }
            audit_mirror = {
                'status': 'not_present',
                'entry_count': None,
                'entries': [],
                'chain_ok': None,
                'head_hash': None,
                'limit_notice': MIRROR_LIMIT_NOTICE,
            }
            if mirror_info['status'] == 'ok':
                rows = conn.execute(
                    f'SELECT * FROM "{MIRROR_TABLE}"'
                    ' WHERE tenant_id=? ORDER BY tenant_seq ASC',
                    (tenant_id,)).fetchall()
                chain_ok = _verify_mirror_rows(rows)
                if not chain_ok:
                    audit_mirror = {
                        'status': 'error',
                        'reason': REASON_MIRROR_CHAIN_BROKEN,
                        'entry_count': None,
                        'entries': [],
                        'chain_ok': False,
                        'head_hash': None,
                        'limit_notice': MIRROR_LIMIT_NOTICE,
                    }
                    errors.append({
                        'store': 'audit_mirror',
                        'reason': REASON_MIRROR_CHAIN_BROKEN,
                    })
                else:
                    entries = []
                    for row in rows:
                        try:
                            detail_value = json.loads(row['detail_json'])
                        except (TypeError, ValueError):
                            detail_value = row['detail_json']
                        entries.append({
                            'mirror_id': int(row['id']),
                            'tenant_seq': int(row['tenant_seq']),
                            'source_module': row['source_module'],
                            'source_event_id': row['source_event_id'],
                            'action': row['action'],
                            'actor': _sanitize_cell('actor', row['actor']),
                            'event_at': row['event_at'],
                            'mirrored_at': row['mirrored_at'],
                            'entity_id': row['entity_id'],
                            'detail': _redact_value(detail_value),
                            'content_hash': row['content_hash'],
                            'prev_hash': row['prev_hash'],
                            'entry_hash': row['entry_hash'],
                        })
                    audit_mirror = {
                        'status': 'ok',
                        'entry_count': len(entries),
                        'entries': entries,
                        'chain_ok': True,
                        'head_hash': rows[-1]['entry_hash'] if rows else None,
                        'limit_notice': MIRROR_LIMIT_NOTICE,
                    }
            elif mirror_info['status'] == 'error':
                audit_mirror = {
                    'status': 'error',
                    'reason': mirror_info['reason'],
                    'entry_count': None,
                    'entries': [],
                    'chain_ok': False,
                    'head_hash': None,
                    'limit_notice': MIRROR_LIMIT_NOTICE,
                }
            tombstone = self._read_tombstone(conn, tenant_id)
            result = {
                'format': EXPORT_FORMAT,
                'version': EXPORT_VERSION,
                'tenant_id': tenant_id,
                'generated_at': generated_at,
                'ok': not errors,
                'data_basis': 'caller_supplied_synthetic_modelled',
                'modelled_or_synthetic_only': True,
                'external_calls': 0,
                'notice': LIFECYCLE_NOTICE,
                'stores': stores,
                'audit_mirror': audit_mirror,
                'tombstone': tombstone,
                'errors': errors,
            }
            digest_source = {
                key: result[key] for key in (
                    'format', 'version', 'tenant_id', 'data_basis',
                    'modelled_or_synthetic_only', 'stores', 'audit_mirror',
                    'tombstone', 'errors',
                )
            }
            result['bundle_sha256'] = hashlib.sha256(
                _canonical_json(digest_source).encode('utf-8')).hexdigest()
            return result
        except sqlite3.Error:
            errors = self._store_errors(REASON_STORE_CORRUPT)
            return {
                'format': EXPORT_FORMAT,
                'version': EXPORT_VERSION,
                'tenant_id': tenant_id,
                'generated_at': generated_at,
                'ok': False,
                'data_basis': 'caller_supplied_synthetic_modelled',
                'modelled_or_synthetic_only': True,
                'external_calls': 0,
                'notice': LIFECYCLE_NOTICE,
                'stores': {
                    store: {'status': 'error',
                            'reason': REASON_STORE_CORRUPT,
                            'record_count': None, 'tables': {}}
                    for store in STORE_NAMES
                },
                'audit_mirror': {
                    'status': 'error', 'reason': REASON_STORE_CORRUPT,
                    'entry_count': None, 'entries': [], 'chain_ok': False,
                },
                'tombstone': None,
                'errors': errors,
                'bundle_sha256': None,
            }
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass

    def _read_tombstone(self, conn, tenant_id):
        try:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (TOMBSTONE_TABLE,)).fetchone()
            if not exists:
                return None
            row = conn.execute(
                f'SELECT * FROM "{TOMBSTONE_TABLE}" WHERE tenant_id=?',
                (tenant_id,)).fetchone()
        except sqlite3.Error:
            return None
        return None if row is None else self._tombstone_public(row)

    @staticmethod
    def _tombstone_hash(row):
        payload = _canonical_json({
            'tenant_id': row['tenant_id'],
            'tombstone_id': row['tombstone_id'],
            'deleted_at': row['deleted_at'],
            'deleted_counts_json': row['deleted_counts_json'],
            'total_deleted': int(row['total_deleted']),
            'mirror_head_hash': row['mirror_head_hash'],
            'mirror_entry_count': int(row['mirror_entry_count']),
            'revision': int(row['revision']),
        })
        return hashlib.sha256(payload.encode('utf-8')).hexdigest()

    @classmethod
    def _tombstone_public(cls, row):
        detail = json.loads(row['deleted_counts_json'])
        tombstone_hash = cls._tombstone_hash(row)
        return {
            'tenant_id': row['tenant_id'],
            'tombstone_id': row['tombstone_id'],
            'deleted_at': row['deleted_at'],
            'deleted_counts': detail,
            'total_deleted': int(row['total_deleted']),
            'mirror_head_hash': row['mirror_head_hash'],
            'mirror_entry_count': int(row['mirror_entry_count']),
            'revision': int(row['revision']),
            'tombstone_hash': row['tombstone_hash'],
            'tombstone_hash_valid': tombstone_hash == row['tombstone_hash'],
        }

    def get_tombstone(self, tenant_id):
        tenant_id = _clean_tenant_id(tenant_id)
        reason = self._path_reason()
        if reason is not None:
            return None
        conn = None
        try:
            conn = self._connect(readonly=True)
            conn.row_factory = sqlite3.Row
            return self._read_tombstone(conn, tenant_id)
        except sqlite3.Error:
            return None
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass

    def verify_tombstone(self, tenant_id):
        tombstone = self.get_tombstone(tenant_id)
        if tombstone is None:
            return {'ok': True, 'present': False, 'reason': None}
        return {
            'ok': bool(tombstone['tombstone_hash_valid']),
            'present': True,
            'reason': None if tombstone['tombstone_hash_valid']
            else 'tombstone_hash_mismatch',
            'tombstone_id': tombstone['tombstone_id'],
        }

    def _new_tombstone_id(self):
        if self._id_generator is None:
            return TOMBSTONE_ID_PREFIX + secrets.token_hex(12)
        try:
            candidate = self._id_generator(TOMBSTONE_ID_PREFIX)
        except Exception:
            raise TenantDataLifecycleValidationError(
                'Tombstone id generator is invalid') from None
        if (not isinstance(candidate, str)
                or re.fullmatch(TOMBSTONE_ID_PATTERN, candidate) is None):
            raise TenantDataLifecycleValidationError(
                'Tombstone id generator is invalid')
        return candidate

    def delete_tenant(self, tenant_id, *, at=None):
        """Delete only tenant_id rows across all five stores and mirror."""
        tenant_id = _clean_tenant_id(tenant_id)
        moment = self._resolve_at(at)
        deleted_at = _iso(moment)
        reason = self._path_reason()
        if reason is not None:
            return {
                'ok': False, 'tenant_id': tenant_id, 'deleted': False,
                'already_deleted': False, 'deleted_at': deleted_at,
                'deleted_counts': {}, 'total_deleted': 0,
                'audit_mirror': {'status': 'error', 'reason': reason},
                'tombstone': None,
                'errors': self._store_errors(reason),
                'notice': LIFECYCLE_NOTICE,
            }
        conn = None
        try:
            conn = self._connect(readonly=False)
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA busy_timeout=5000')
            store_info, mirror_info, errors = self._inspect_schema(conn)
            mirror_rows = []
            mirror_status = 'not_present'
            if mirror_info['status'] == 'ok':
                mirror_rows = conn.execute(
                    f'SELECT * FROM "{MIRROR_TABLE}" WHERE tenant_id=? '
                    'ORDER BY tenant_seq ASC', (tenant_id,)).fetchall()
                if not _verify_mirror_rows(mirror_rows):
                    errors.append({
                        'store': 'audit_mirror',
                        'reason': REASON_MIRROR_CHAIN_BROKEN,
                    })
                    mirror_status = 'error'
                else:
                    mirror_status = 'ok'
            elif mirror_info['status'] == 'error':
                errors.append({
                    'store': 'audit_mirror',
                    'reason': mirror_info['reason'],
                })
                mirror_status = 'error'
            if errors:
                return {
                    'ok': False, 'tenant_id': tenant_id, 'deleted': False,
                    'already_deleted': False, 'deleted_at': deleted_at,
                    'deleted_counts': {}, 'total_deleted': 0,
                    'audit_mirror': {
                        'status': mirror_status,
                        'mode': 'none',
                        'reason': errors[-1]['reason'] if errors else None,
                    },
                    'tombstone': None,
                    'errors': errors,
                    'notice': LIFECYCLE_NOTICE,
                }
            existing_tombstone = self._read_tombstone(conn, tenant_id)
            counts = {}
            total = 0
            for store in STORE_NAMES:
                store_counts = {}
                for table in store_info[store]['tables']:
                    count = int(conn.execute(
                        f'SELECT COUNT(*) FROM "{table}" WHERE tenant_id=?',
                        (tenant_id,)).fetchone()[0])
                    store_counts[table] = count
                    total += count
                counts[store] = store_counts
            mirror_count = len(mirror_rows)
            total_with_mirror = total + mirror_count
            if total_with_mirror == 0:
                return {
                    'ok': True, 'tenant_id': tenant_id, 'deleted': False,
                    'already_deleted': existing_tombstone is not None,
                    'deleted_at': deleted_at,
                    'deleted_counts': counts,
                    'total_deleted': 0,
                    'audit_mirror': {
                        'status': mirror_status,
                        'mode': 'tombstoned_delete'
                        if existing_tombstone is not None else 'none',
                        'deleted_entries': 0,
                        'previous_head_hash': None,
                        'previous_entry_count': 0,
                        'chain_verified_before': True
                        if mirror_status == 'ok' else None,
                        'tombstone_id': (
                            existing_tombstone['tombstone_id']
                            if existing_tombstone else None),
                        'limit_notice': MIRROR_LIMIT_NOTICE,
                    },
                    'tombstone': existing_tombstone,
                    'errors': [],
                    'notice': LIFECYCLE_NOTICE,
                }
            previous_head = (
                mirror_rows[-1]['entry_hash']
                if mirror_rows else (existing_tombstone['mirror_head_hash']
                                     if existing_tombstone else None))
            records = []
            try:
                conn.execute('BEGIN IMMEDIATE')
                target_tables = [
                    table for store in STORE_NAMES
                    for table in store_info[store]['tables']
                ]
                if mirror_status == 'ok':
                    target_tables.append(MIRROR_TABLE)
                placeholders = ','.join('?' for _ in target_tables)
                triggers = conn.execute(
                    'SELECT name, sql FROM sqlite_master '
                    "WHERE type='trigger' AND tbl_name IN ("
                    + placeholders + ') ORDER BY name', target_tables).fetchall()
                for trigger in triggers:
                    name = str(trigger['name']).replace('"', '""')
                    conn.execute(f'DROP TRIGGER "{name}"')
                for store in STORE_NAMES:
                    for table in store_info[store]['tables']:
                        cursor = conn.execute(
                            f'DELETE FROM "{table}" WHERE tenant_id=?',
                            (tenant_id,))
                        if cursor.rowcount != counts[store][table]:
                            raise sqlite3.DatabaseError('delete count mismatch')
                if mirror_status == 'ok':
                    cursor = conn.execute(
                        f'DELETE FROM "{MIRROR_TABLE}" WHERE tenant_id=?',
                        (tenant_id,))
                    if cursor.rowcount != mirror_count:
                        raise sqlite3.DatabaseError('mirror delete mismatch')
                conn.execute(
                    f'CREATE TABLE IF NOT EXISTS "{TOMBSTONE_TABLE}" ('
                    'tenant_id TEXT PRIMARY KEY, tombstone_id TEXT NOT NULL, '
                    'deleted_at TEXT NOT NULL, deleted_counts_json TEXT NOT NULL, '
                    'total_deleted INTEGER NOT NULL, mirror_head_hash TEXT, '
                    'mirror_entry_count INTEGER NOT NULL, '
                    'revision INTEGER NOT NULL CHECK(revision >= 1), '
                    'tombstone_hash TEXT NOT NULL)')
                revision = (
                    int(existing_tombstone['revision']) + 1
                    if existing_tombstone is not None else 1)
                tombstone_id = self._new_tombstone_id()
                counts_json = _canonical_json(counts)
                row = {
                    'tenant_id': tenant_id,
                    'tombstone_id': tombstone_id,
                    'deleted_at': deleted_at,
                    'deleted_counts_json': counts_json,
                    'total_deleted': total_with_mirror,
                    'mirror_head_hash': previous_head,
                    'mirror_entry_count': mirror_count,
                    'revision': revision,
                }
                tombstone_hash = self._tombstone_hash(row)
                conn.execute(
                    f'INSERT INTO "{TOMBSTONE_TABLE}"('
                    'tenant_id, tombstone_id, deleted_at, deleted_counts_json, '
                    'total_deleted, mirror_head_hash, mirror_entry_count, '
                    'revision, tombstone_hash) '
                    'VALUES(?,?,?,?,?,?,?,?,?) '
                    'ON CONFLICT(tenant_id) DO UPDATE SET '
                    'tombstone_id=excluded.tombstone_id, '
                    'deleted_at=excluded.deleted_at, '
                    'deleted_counts_json=excluded.deleted_counts_json, '
                    'total_deleted=excluded.total_deleted, '
                    'mirror_head_hash=excluded.mirror_head_hash, '
                    'mirror_entry_count=excluded.mirror_entry_count, '
                    'revision=excluded.revision, '
                    'tombstone_hash=excluded.tombstone_hash',
                    (tenant_id, tombstone_id, deleted_at, counts_json,
                     total_with_mirror, previous_head, mirror_count, revision,
                     tombstone_hash))
                for trigger in triggers:
                    sql = trigger['sql']
                    if not isinstance(sql, str) or not sql.strip():
                        raise sqlite3.DatabaseError('trigger sql missing')
                    conn.execute(sql)
                conn.commit()
                records = triggers
            except TenantDataLifecycleError:
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
                raise
            except sqlite3.Error:
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
                return {
                    'ok': False, 'tenant_id': tenant_id, 'deleted': False,
                    'already_deleted': False, 'deleted_at': deleted_at,
                    'deleted_counts': {}, 'total_deleted': 0,
                    'audit_mirror': {
                        'status': mirror_status,
                        'mode': 'none',
                        'reason': 'store_write_failed',
                    },
                    'tombstone': existing_tombstone,
                    'errors': [{'store': 'database',
                                'reason': 'store_write_failed'}],
                    'notice': LIFECYCLE_NOTICE,
                }
            tombstone = self.get_tombstone(tenant_id)
            return {
                'ok': True,
                'tenant_id': tenant_id,
                'deleted': True,
                'already_deleted': False,
                'deleted_at': deleted_at,
                'deleted_counts': counts,
                'total_deleted': total_with_mirror,
                'audit_mirror': {
                    'status': mirror_status,
                    'mode': 'tombstoned_delete'
                    if mirror_status == 'ok' else 'none',
                    'deleted_entries': mirror_count,
                    'previous_head_hash': previous_head,
                    'previous_entry_count': mirror_count,
                    'chain_verified_before': True
                    if mirror_status == 'ok' else None,
                    'tombstone_id': tombstone_id,
                    'post_delete_verify': {
                        'ok': True, 'checked': 0,
                    } if mirror_status == 'ok' else None,
                    'limit_notice': MIRROR_LIMIT_NOTICE,
                },
                'tombstone': tombstone,
                'errors': [],
                'notice': LIFECYCLE_NOTICE,
            }
        except sqlite3.Error:
            return {
                'ok': False, 'tenant_id': tenant_id, 'deleted': False,
                'already_deleted': False, 'deleted_at': deleted_at,
                'deleted_counts': {}, 'total_deleted': 0,
                'audit_mirror': {
                    'status': 'error', 'mode': 'none',
                    'reason': REASON_STORE_CORRUPT,
                },
                'tombstone': None,
                'errors': self._store_errors(REASON_STORE_CORRUPT),
                'notice': LIFECYCLE_NOTICE,
            }
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass


PilotTenantDataLifecycleStore = PilotTenantDataLifecycle
TenantDataLifecycle = PilotTenantDataLifecycle

__all__ = [
    'EXPORT_FORMAT', 'EXPORT_VERSION', 'TOMBSTONE_TABLE',
    'TOMBSTONE_ID_PREFIX', 'TOMBSTONE_ID_PATTERN', 'STORE_TABLES',
    'STORE_NAMES', 'MIRROR_TABLE', 'MIRROR_COLUMNS', 'LIFECYCLE_NOTICE',
    'MIRROR_LIMIT_NOTICE', 'REASON_STORE_MISSING', 'REASON_STORE_CORRUPT',
    'REASON_STORE_UNREADABLE', 'REASON_TABLES_MISSING',
    'REASON_SCHEMA_INVALID', 'REASON_MIRROR_CHAIN_BROKEN',
    'REASON_MIRROR_SCHEMA_INVALID', 'TenantDataLifecycleError',
    'TenantDataLifecycleValidationError',
    'TenantDataLifecycleStorageError', 'PilotTenantDataLifecycle',
    'PilotTenantDataLifecycleStore', 'TenantDataLifecycle',
]

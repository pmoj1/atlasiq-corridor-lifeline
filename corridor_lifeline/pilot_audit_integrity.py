"""Tenant-scoped pilot audit-log integrity verification backend (A331).

Audit of existing audit/hash-chain code before this module (2026-12-21):
- ``tenant_auth.py`` defines ``AUDIT_GENESIS``, ``audit_entry_hash`` and
  ``verify_chain_rows`` (ordered ``id`` sequence + prev/entry SHA-256 chain
  verdicts). ``TenantAuthStore.verify_audit_chain()`` and
  ``PilotStore.verify_audit_chain()`` verify their full table chains ordered by
  the shared global autoincrement ``id``; ``TenantAuditLog.verify_chain()``
  likewise verifies the full ``tenant_audit_log`` table including all tenants.
- Existing tests (``tests/test_pilot_audit_chain_tamper.py`` etc.) prove global
  chain tamper/deletion/reorder detection and safe ``ok/checked/broken_at/reason``
  verdicts, but there is no reusable tenant-scoped verifier over supplied
  audit-style records with per-tenant sequence validation, deterministic chain
  construction, injected clock, strict input validation/sanitisation and
  explicit cross-tenant chain rejection.
- ``tenant_audit.py`` provides the append-only store-specific sanitizer and
  chain append path but is a SQLite store, not a tenant-only integrity
  verifier over arbitrary audit-style records.
Existing primitives ``AUDIT_GENESIS`` and ``audit_entry_hash`` are reused here
rather than duplicated; this module does not edit ``tenant_audit.py``,
``tenant_auth.py``, ``pilot_data.py``, ``mining_server.py`` or any existing
file.

Public contract:
- Canonical audit-style record fields: ``sequence`` (positive integer per
  tenant, expected contiguous from ``start_sequence``/``expected_start_sequence``),
  ``tenant_id``, ``at`` (timezone-aware datetime/ISO-8601/epoch seconds,
  normalized UTC ISO microseconds), ``actor``, ``action`` (bounded lowercase
  action pattern), optional ``entity_id`` (None or bounded text) and optional
  ``detail`` (JSON-safe mapping/list/scalar or JSON text; sensitive keys and
  secret-assignment text are redacted to ``[REDACTED]``, depth/item/int/char
  caps enforced, non-finite floats rejected).
- ``build_tenant_audit_chain(tenant_id, records, *, start_sequence=1,
  clock=None, max_records=DEFAULT_MAX_RECORDS)`` deterministically builds a
  contiguous per-tenant SHA-256 hash chain from audit-style records. Missing
  ``at`` values use the injected ``clock`` callable (default ``time.time``);
  ``clock`` values may be timezone-aware datetimes or finite numeric epoch
  seconds. Records are pure inputs (not mutated); output records contain
  ``sequence``, ``tenant_id``, normalized ``at``, cleaned ``actor``, ``action``,
  ``entity_id``, canonical JSON-text ``detail``, ``prev_hash`` and
  ``entry_hash``. Supplied record ``sequence`` values must match the expected
  contiguous sequence; a record tagged with a different tenant raises
  ``AuditIntegrityScopeError`` (strict tenant isolation). Unknown keys and
  invalid values raise static ``AuditIntegrityValidationError`` messages that
  never echo raw secret-like values.
- ``verify_tenant_audit_chain(tenant_id, records, *,
  expected_start_sequence=1, max_records=DEFAULT_MAX_RECORDS)`` verifies
  supplied audit-style chained records for one tenant without calling any
  external service. Verdicts are deterministic safe dicts with exact keys
  ``{ok, checked, broken_at, reason}`` (same shape convention as
  ``verify_chain_rows``): ``ok=True`` for an intact contiguous chain (including
  empty); failures report ``prev_hash_mismatch``, ``entry_hash_mismatch``,
  ``sequence_gap``, ``sequence_order``, ``duplicate_sequence`` or
  ``tenant_mismatch``. A chain containing a record for another tenant never
  verifies as intact (``tenant_mismatch``); foreign/unscoped input is never
  merged into the target tenant chain. No raw record values, actors, details,
  tenants, secrets or paths are returned in the verdict.
- All validation is strict and static: malformed tenant/record/sequence/hash/
  timestamp/detail/clock input raises safe errors without echoing secret-like
  values; no network, email, provider, deployment or package action occurs.
  Synthetic tests only. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
import json
import math
import re
import time

from .tenant_auth import AUDIT_GENESIS, audit_entry_hash

CHAIN_FORMAT = 'atlasiq-pilot-audit-chain'
CHAIN_VERSION = 1
GENESIS_HASH = AUDIT_GENESIS
REDACTED = '[REDACTED]'
DEFAULT_MAX_RECORDS = 10000
MAX_RECORDS = 100000
MAX_TENANT_ID_LENGTH = 200
MAX_ACTOR_LENGTH = 254
MAX_ACTION_LENGTH = 64
MAX_ENTITY_ID_LENGTH = 200
MAX_DETAIL_CHARS = 4096
MAX_DETAIL_DEPTH = 6
MAX_DETAIL_ITEMS = 200
MAX_DETAIL_KEYS = 100
MAX_DETAIL_KEY_LENGTH = 100
MAX_INTEGER_BITS = 1024
FAILURE_REASONS = (
    'prev_hash_mismatch',
    'entry_hash_mismatch',
    'sequence_gap',
    'sequence_order',
    'duplicate_sequence',
    'tenant_mismatch',
)
_BUILD_KEYS = frozenset({
    'tenant_id', 'sequence', 'at', 'actor', 'action', 'entity_id', 'detail',
})
_VERIFY_KEYS = _BUILD_KEYS | frozenset({'prev_hash', 'entry_hash'})
_ACTION = re.compile(r'^[a-z][a-z0-9_.:-]{0,63}$')
_HEX64 = re.compile(r'^[0-9a-f]{64}$')
_SENSITIVE_KEY = re.compile(
    r'(?i)(password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|'
    r'signature|access[_-]?key|dsn)'
)
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key)'
    r'\s*[:=])|^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|'
    r'atlasiq_session)=|pbkdf2_sha256\$[0-9]+\$'
)


class AuditIntegrityError(ValueError):
    """Base safe error for audit integrity operations."""


class AuditIntegrityValidationError(AuditIntegrityError):
    """Invalid input/record/clock/sequence/hash for audit integrity."""


class AuditIntegrityScopeError(AuditIntegrityError):
    """Input or record is not scoped to the requested tenant."""


def _clean_tenant_id(tenant_id):
    if not isinstance(tenant_id, str) or not tenant_id:
        raise AuditIntegrityValidationError('tenant_id is required')
    if (len(tenant_id) > MAX_TENANT_ID_LENGTH
            or tenant_id != tenant_id.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in tenant_id)):
        raise AuditIntegrityValidationError('tenant_id is invalid')
    return tenant_id


def _clean_positive_int(value, label):
    if type(value) is not int or value < 1:
        raise AuditIntegrityValidationError(
            f'{label} must be a positive integer')
    return value


def _clean_text(value, label, max_length, *, allow_empty=False,
                check_secret=False):
    if not isinstance(value, str):
        raise AuditIntegrityValidationError(f'{label} must be text')
    if not value and not allow_empty:
        raise AuditIntegrityValidationError(f'{label} is required')
    if len(value) > max_length:
        raise AuditIntegrityValidationError(f'{label} is too long')
    if value != value.strip():
        raise AuditIntegrityValidationError(
            f'{label} must not have leading or trailing whitespace')
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise AuditIntegrityValidationError(
            f'{label} contains control characters')
    if check_secret and _SECRET_TEXT.search(value):
        raise AuditIntegrityValidationError(
            f'{label} must not contain secret-like values')
    return value


def _validate_action(action):
    if not isinstance(action, str) or _ACTION.fullmatch(action) is None:
        raise AuditIntegrityValidationError(
            'action must be 1-64 characters of lowercase letters, digits, '
            '_, ., : or -')
    return action


def _validate_hash(value, label):
    if not isinstance(value, str) or _HEX64.fullmatch(value) is None:
        raise AuditIntegrityValidationError(
            f'{label} must be a 64-character lowercase hexadecimal hash')
    return value


def _coerce_instant(value, label):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            raise AuditIntegrityValidationError(
                f'{label} must be a timezone-aware timestamp')
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise AuditIntegrityValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError
            parsed = datetime.fromtimestamp(number, timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise AuditIntegrityValidationError(
                f'{label} must be a timezone-aware timestamp') from None
    else:
        raise AuditIntegrityValidationError(
            f'{label} must be a timezone-aware timestamp')
    try:
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError
        return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')
    except (ValueError, OverflowError):
        raise AuditIntegrityValidationError(
            f'{label} must be a timezone-aware timestamp') from None


def _safe_clock_value(clock):
    active = time.time if clock is None else clock
    if not callable(active):
        raise AuditIntegrityValidationError('clock must be callable')
    try:
        value = active()
    except Exception:
        raise AuditIntegrityValidationError('clock is invalid') from None
    return _coerce_instant(value, 'clock')


def _sanitize_detail(value, depth=0):
    if depth > MAX_DETAIL_DEPTH:
        raise AuditIntegrityValidationError('detail is nested too deeply')
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        if len(value) > MAX_DETAIL_CHARS:
            raise AuditIntegrityValidationError('detail is too large')
        return REDACTED if _SECRET_TEXT.search(value) else value
    if isinstance(value, int):
        if value.bit_length() > MAX_INTEGER_BITS:
            raise AuditIntegrityValidationError(
                'detail contains an out-of-range integer')
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise AuditIntegrityValidationError(
                'detail must contain finite JSON-safe values')
        return value
    if isinstance(value, (list, tuple)):
        if len(value) > MAX_DETAIL_ITEMS:
            raise AuditIntegrityValidationError('detail list is too long')
        return [_sanitize_detail(item, depth + 1) for item in value]
    if isinstance(value, Mapping):
        if len(value) > MAX_DETAIL_KEYS:
            raise AuditIntegrityValidationError(
                'detail object has too many fields')
        cleaned = {}
        for key, item in value.items():
            if (not isinstance(key, str) or not key
                    or len(key) > MAX_DETAIL_KEY_LENGTH
                    or any(ord(char) < 32 or ord(char) == 127 for char in key)):
                raise AuditIntegrityValidationError(
                    'detail keys must be bounded JSON text')
            cleaned[key] = (
                REDACTED if _SENSITIVE_KEY.search(key)
                else _sanitize_detail(item, depth + 1)
            )
        return cleaned
    raise AuditIntegrityValidationError(
        'detail must contain finite JSON-safe values')


def _canonical_detail(value):
    if value is None:
        parsed = {}
    elif isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError, OverflowError):
            parsed = value
    else:
        parsed = value
    cleaned = _sanitize_detail(parsed)
    try:
        encoded = json.dumps(
            cleaned, sort_keys=True, allow_nan=False, ensure_ascii=True,
            separators=(',', ':'))
    except (TypeError, ValueError, OverflowError):
        raise AuditIntegrityValidationError(
            'detail must contain finite JSON-safe values') from None
    if len(encoded) > MAX_DETAIL_CHARS:
        raise AuditIntegrityValidationError('detail is too large')
    return encoded


def _clean_optional_entity_id(record):
    if 'entity_id' not in record or record.get('entity_id') is None:
        return None
    entity_id = _clean_text(
        record.get('entity_id'), 'entity_id', MAX_ENTITY_ID_LENGTH,
        allow_empty=True, check_secret=True)
    return entity_id


def _clean_record_fields(record):
    if not isinstance(record, Mapping):
        raise AuditIntegrityValidationError('record must be an object')
    actor = _clean_text(
        record.get('actor'), 'actor', MAX_ACTOR_LENGTH, check_secret=True)
    action = _validate_action(record.get('action'))
    entity_id = _clean_optional_entity_id(record)
    detail_json = _canonical_detail(record.get('detail'))
    return actor, action, entity_id, detail_json


def _normalise_record_for_verify(record, tenant_id):
    if not isinstance(record, Mapping):
        raise AuditIntegrityValidationError('record must be an object')
    unknown = set(record) - _VERIFY_KEYS
    if unknown:
        raise AuditIntegrityValidationError(
            'record contains an unknown field')
    for required in ('sequence', 'tenant_id', 'at', 'actor', 'action',
                     'prev_hash', 'entry_hash'):
        if required not in record:
            raise AuditIntegrityValidationError(
                f'record missing required field: {required}')
    sequence = _clean_positive_int(record.get('sequence'), 'sequence')
    raw_tenant = record.get('tenant_id')
    if not isinstance(raw_tenant, str) or not raw_tenant:
        raise AuditIntegrityValidationError('tenant_id is required')
    if (len(raw_tenant) > MAX_TENANT_ID_LENGTH
            or raw_tenant != raw_tenant.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in raw_tenant)):
        raise AuditIntegrityValidationError('tenant_id is invalid')
    at = _coerce_instant(record.get('at'), 'at')
    actor, action, entity_id, detail_json = _clean_record_fields(record)
    prev_hash = _validate_hash(record.get('prev_hash'), 'prev_hash')
    entry_hash = _validate_hash(record.get('entry_hash'), 'entry_hash')
    fields = [sequence, tenant_id, at, actor, action, entity_id, detail_json]
    return {
        'sequence': sequence,
        'raw_tenant_id': raw_tenant,
        'prev_hash': prev_hash,
        'entry_hash': entry_hash,
        'fields': fields,
    }


def _normalise_record_for_build(record, tenant_id, expected_sequence, clock):
    if not isinstance(record, Mapping):
        raise AuditIntegrityValidationError('record must be an object')
    unknown = set(record) - _BUILD_KEYS
    if unknown:
        raise AuditIntegrityValidationError(
            'record contains an unknown field')
    if 'tenant_id' in record and record.get('tenant_id') is not None:
        supplied_tenant = record.get('tenant_id')
        if not isinstance(supplied_tenant, str) or not supplied_tenant:
            raise AuditIntegrityValidationError('tenant_id is required')
        if (len(supplied_tenant) > MAX_TENANT_ID_LENGTH
                or supplied_tenant != supplied_tenant.strip()
                or any(ord(char) < 32 or ord(char) == 127
                       or char.isspace() for char in supplied_tenant)):
            raise AuditIntegrityValidationError('tenant_id is invalid')
        if supplied_tenant != tenant_id:
            raise AuditIntegrityScopeError(
                'Record belongs to another tenant; refused')
    if 'sequence' in record and record.get('sequence') is not None:
        sequence = _clean_positive_int(record.get('sequence'), 'sequence')
        if sequence != expected_sequence:
            raise AuditIntegrityValidationError(
                'record sequence does not match expected sequence')
    else:
        sequence = expected_sequence
    raw_at = record.get('at')
    if raw_at is None:
        at = _safe_clock_value(clock)
    else:
        at = _coerce_instant(raw_at, 'at')
    actor, action, entity_id, detail_json = _clean_record_fields(record)
    fields = [sequence, tenant_id, at, actor, action, entity_id, detail_json]
    return {
        'sequence': sequence,
        'at': at,
        'actor': actor,
        'action': action,
        'entity_id': entity_id,
        'detail_json': detail_json,
        'fields': fields,
    }


def _validate_collection(records, max_records):
    _clean_positive_int(max_records, 'max_records')
    if max_records > MAX_RECORDS:
        raise AuditIntegrityValidationError(
            f'max_records must not exceed {MAX_RECORDS}')
    if isinstance(records, (str, bytes)) or not hasattr(records, '__iter__'):
        raise AuditIntegrityValidationError(
            'records must be an iterable of audit records')
    return records


def _failure(checked, broken_at, reason):
    return {
        'ok': False,
        'checked': checked,
        'broken_at': broken_at,
        'reason': reason,
    }


def build_tenant_audit_chain(tenant_id, records, *, start_sequence=1,
                             clock=None, max_records=DEFAULT_MAX_RECORDS):
    """Build a deterministic contiguous per-tenant SHA-256 audit hash chain."""
    tenant_id = _clean_tenant_id(tenant_id)
    start_sequence = _clean_positive_int(start_sequence, 'start_sequence')
    _validate_collection(records, max_records)
    if clock is not None and not callable(clock):
        raise AuditIntegrityValidationError('clock must be callable')
    chain = []
    prev_hash = GENESIS_HASH
    expected_sequence = start_sequence
    count = 0
    for record in records:
        count += 1
        if count > max_records:
            raise AuditIntegrityValidationError(
                'too many audit records for max_records')
        normalised = _normalise_record_for_build(
            record, tenant_id, expected_sequence, clock)
        entry_hash = audit_entry_hash(prev_hash, normalised['fields'])
        chain.append({
            'sequence': normalised['sequence'],
            'tenant_id': tenant_id,
            'at': normalised['at'],
            'actor': normalised['actor'],
            'action': normalised['action'],
            'entity_id': normalised['entity_id'],
            'detail': normalised['detail_json'],
            'prev_hash': prev_hash,
            'entry_hash': entry_hash,
        })
        prev_hash = entry_hash
        expected_sequence += 1
    return chain


def verify_tenant_audit_chain(tenant_id, records, *,
                              expected_start_sequence=1,
                              max_records=DEFAULT_MAX_RECORDS):
    """Verify a per-tenant audit hash chain and return a safe verdict dict."""
    tenant_id = _clean_tenant_id(tenant_id)
    expected_sequence = _clean_positive_int(
        expected_start_sequence, 'expected_start_sequence')
    _validate_collection(records, max_records)
    prev_hash = GENESIS_HASH
    checked = 0
    seen = set()
    count = 0
    for record in records:
        count += 1
        if count > max_records:
            raise AuditIntegrityValidationError(
                'too many audit records for max_records')
        normalised = _normalise_record_for_verify(record, tenant_id)
        sequence = normalised['sequence']
        if normalised['raw_tenant_id'] != tenant_id:
            return _failure(checked, sequence, 'tenant_mismatch')
        if sequence in seen:
            return _failure(checked, sequence, 'duplicate_sequence')
        if sequence < expected_sequence:
            return _failure(checked, sequence, 'sequence_order')
        if sequence > expected_sequence:
            return _failure(checked, sequence, 'sequence_gap')
        if normalised['prev_hash'] != prev_hash:
            return _failure(checked, sequence, 'prev_hash_mismatch')
        if normalised['entry_hash'] != audit_entry_hash(
                prev_hash, normalised['fields']):
            return _failure(checked, sequence, 'entry_hash_mismatch')
        seen.add(sequence)
        prev_hash = normalised['entry_hash']
        expected_sequence += 1
        checked += 1
    return {
        'ok': True,
        'checked': checked,
        'broken_at': None,
        'reason': None,
    }


build_audit_chain = build_tenant_audit_chain
verify_audit_chain = verify_tenant_audit_chain

__all__ = [
    'CHAIN_FORMAT',
    'CHAIN_VERSION',
    'GENESIS_HASH',
    'REDACTED',
    'DEFAULT_MAX_RECORDS',
    'MAX_RECORDS',
    'FAILURE_REASONS',
    'AuditIntegrityError',
    'AuditIntegrityValidationError',
    'AuditIntegrityScopeError',
    'build_tenant_audit_chain',
    'verify_tenant_audit_chain',
    'build_audit_chain',
    'verify_audit_chain',
]

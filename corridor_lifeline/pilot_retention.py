"""Tenant-scoped pilot data-retention and deletion backend (A304, stdlib only).

Audit of existing capabilities before this module (2026-12-21):
- ``PilotStore`` (``pilot_data.py``) stores tenant-scoped readings and a
  hash-chained ``pilot_audit`` trail. Its only deletion API is
  ``delete_site_readings(tenant_id, site_id, actor=...)`` which atomically
  deletes every reading for one own-tenant site and appends a ``data_deletion``
  audit row; there is no individual-reading delete and no retention job.
- ``FeedbackStore`` (``feedback_loop.py``) is tenant-scoped for
  create/get/list/update/summary but exposes no delete API. This module adds
  exact-ID, tenant-scoped deletion of own-tenant ``pilot_feedback`` rows in a
  short ``BEGIN IMMEDIATE`` transaction on the existing private SQLite path
  (without editing ``feedback_loop.py`` or changing its schema).
- ``DocumentIngestionService`` (A289) and durable ``PilotDocumentStore``
  (A295) are tenant-scoped and already expose ``delete_upload(tenant_id,
  upload_id)``; this module reads their metadata via ``list_uploads`` and
  executes document deletions through that existing method.
- Audit stores (``pilot_audit``, ``auth_audit``, ``TenantAuditLog``) are
  append-only/hash-chained and the retention/redaction policy for audit and
  account/session closure is explicitly OPEN in founder documentation. This
  module therefore NEVER deletes, rewrites or redacts audit rows or auth
  users/sessions/tenants: those categories are listed as protected in every
  plan and audit event.
- ``pilot-retention-export-deletion-checklist.md`` and
  ``pilot-data-lifecycle-offboarding.md`` record that no retention period is
  decided or enforced by code. This module deliberately has **no default
  retention window**: ``RetentionPolicy()`` disables every category until a
  caller supplies explicit positive day values.

Public API (no existing files or ``mining_server.py`` are edited by this lane):
- ``RetentionPolicy(readings_days=None, feedback_days=None, documents_days=None,
  policy_id='explicit-policy')``: explicit policy configuration; ``None``
  disables a category, positive whole days enable expiry. No default days.
- ``evaluate_retention_records(records, *, category, policy, now=None)``: pure
  evaluation of supplied tenant records (readings age by ``measured_at``;
  feedback/documents by ``created_at``) returning per-record eligible/retained
  status/counts; malformed/naive/missing timestamps are retained, never deleted.
- ``build_retention_plan(principal, *, auth, policy, pilot_store=None,
  feedback_store=None, document_store=None, now=None)``: authenticated read-only
  dry-run plan. ``TenantAuthStore.require_tenant`` validates the principal
  before any store read; the tenant id is never a caller parameter and every
  returned row is checked for the authenticated tenant id. Readings are planned
  as site deletions only when every own-tenant reading for that site is expired
  (because existing ``delete_site_readings`` is per-site); partially-expired
  sites are listed under ``deferred`` and are NOT deleted, avoiding over-deletion
  of newer readings. Feedback/documents are exact-ID actions. Plan contains the
  explicit policy/cutoffs, per-category evaluation counts, deterministic sorted
  actions/deferred entries, counts, protected categories and a ``plan_sha256``
  integrity digest. It never mutates data.
- ``execute_retention_plan(plan, principal, *, auth, pilot_store=None,
  feedback_store=None, document_store=None, now=None)``: separate execute
  entry point. Re-validates the authenticated tenant, plan digest and action
  schema before any mutation, preflights all stores/feedback DB and current
  reading-site contents (a changed site raises ``RetentionPlanStale`` before
  any deletion), then executes only actions in the approved plan. Re-running the
  same plan after deletion is idempotent: absent records become
  ``already_applied`` with zero deletions/errors and no duplicate audit event.
- ``build_retention_audit_event(plan, receipt)``: generates a fixed-schema,
  count-only audit-event payload for execution with deletions. It contains NO
  record ids, site ids, upload ids, filenames, feedback text, reading values,
  actor email or secret values (only own tenant id, validated policy id, plan
  digest/counts, status/counts and fixed protected category names); text fields
  are additionally secret-pattern sanitized. Wiring can append the returned
  event to ``TenantAuditLog`` with action ``retention_deletion``.

Wiring points (exact locations are listed in the A304 DONE entry; this module
does not edit ``mining_server.py``, ``scripts/atlasiq`` or other lanes' files).
No scheduler/automatic expiry job, no account/tenant closure, no audit
purge/redaction, no backup or export-copy deletion is added. Synthetic local
SQLite/in-memory fixtures only. **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import inspect
import json
import re
import sqlite3
from pathlib import Path

RETENTION_CATEGORIES = ('readings', 'feedback', 'documents')
TIMESTAMP_FIELDS = {
    'readings': 'measured_at',
    'feedback': 'created_at',
    'documents': 'created_at',
}
PROTECTED_CATEGORY_NAMES = (
    'accounts_sessions',
    'auth_audit',
    'pilot_audit',
    'tenant_audit',
)
PLAN_FORMAT = 'atlasiq-pilot-retention-plan'
PLAN_VERSION = 1
RECEIPT_FORMAT = 'atlasiq-pilot-retention-receipt'
RECEIPT_VERSION = 1
AUDIT_EVENT_FORMAT = 'atlasiq-pilot-retention-audit-event'
AUDIT_EVENT_VERSION = 1
AUDIT_ACTION = 'retention_deletion'
PAGE_SIZE = 500
MAX_ROWS_PER_SOURCE = 100000
MAX_RETENTION_DAYS = 36500
MAX_PLAN_ID_LENGTH = 200
REDACTED = '[REDACTED]'

_POLICY_ID = re.compile(r'^[a-z0-9][a-z0-9_.:-]{0,63}$')
_SHA256 = re.compile(r'^[0-9a-f]{64}$')
_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|private[_-]?key)\s*[:=])|'
    r'^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|'
    r'pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$[0-9a-f]+'
)
_PROTECTED_CATEGORIES = (
    {'category': 'pilot_audit', 'reason': 'append_only_audit_retention_open'},
    {'category': 'auth_audit', 'reason': 'append_only_audit_retention_open'},
    {'category': 'tenant_audit', 'reason': 'append_only_audit_retention_open'},
    {'category': 'accounts_sessions', 'reason': 'account_closure_not_supported'},
)


class RetentionError(ValueError):
    """Base safe error for tenant retention/deletion operations."""


class RetentionPolicyError(RetentionError):
    """Invalid retention policy, clock or record evaluation input."""


class RetentionScopeError(RetentionError):
    """A request/plan/row is not scoped to the authenticated tenant."""


class RetentionPlanError(RetentionError):
    """Retention plan is malformed, tampered or not canonical."""


class RetentionPlanStale(RetentionError):
    """Current state changed since the dry-run plan; nothing was deleted."""


class RetentionExecutionError(RetentionError):
    """Retention execution could not proceed or failed safely."""


@dataclass(frozen=True)
class RetentionPolicy:
    """Explicit per-category retention policy; no default deletion window."""

    readings_days: int | None = None
    feedback_days: int | None = None
    documents_days: int | None = None
    policy_id: str = 'explicit-policy'

    def __post_init__(self):
        for label, value in (
                ('readings_days', self.readings_days),
                ('feedback_days', self.feedback_days),
                ('documents_days', self.documents_days)):
            if value is not None and (
                    type(value) is not int or not 1 <= value <= MAX_RETENTION_DAYS):
                raise RetentionPolicyError(
                    f'{label} must be a positive whole number of days between '
                    f'1 and {MAX_RETENTION_DAYS}, or null to disable')
        if not isinstance(self.policy_id, str) or not _POLICY_ID.match(self.policy_id):
            raise RetentionPolicyError(
                'policy_id must be 1-64 lowercase letters, digits, _, ., : or -')

    def days_for(self, category):
        if category not in RETENTION_CATEGORIES:
            raise RetentionPolicyError('Unknown retention category')
        return {
            'readings': self.readings_days,
            'feedback': self.feedback_days,
            'documents': self.documents_days,
        }[category]

    def enabled_categories(self):
        return tuple(
            category for category in RETENTION_CATEGORIES
            if self.days_for(category) is not None)

    def cutoff(self, category, now=None):
        days = self.days_for(category)
        if days is None:
            return None
        return _normalize_now(now) - timedelta(days=days)

    def to_dict(self):
        return {
            'policy_id': self.policy_id,
            'readings_days': self.readings_days,
            'feedback_days': self.feedback_days,
            'documents_days': self.documents_days,
        }


def _format_instant(value):
    return value.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _normalize_now(now):
    if now is None:
        parsed = datetime.now(timezone.utc)
    elif isinstance(now, datetime):
        parsed = now
    elif isinstance(now, str):
        if not now or len(now) > 80:
            raise RetentionPolicyError('now must be a timezone-aware datetime')
        try:
            parsed = datetime.fromisoformat(now.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            raise RetentionPolicyError('now must be a timezone-aware datetime') from None
    else:
        raise RetentionPolicyError('now must be a timezone-aware datetime')
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise RetentionPolicyError('now must be a timezone-aware datetime')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise RetentionPolicyError('now must be a timezone-aware datetime') from None


def _parse_record_instant(value):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        if not value or len(value) > 80:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except (ValueError, TypeError, OverflowError):
            return None
    else:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def _sanitize_text(value):
    if value is None:
        return ''
    text = str(value)
    return REDACTED if _SECRET_TEXT.search(text) else text


def _require_policy(policy):
    if not isinstance(policy, RetentionPolicy):
        raise RetentionPolicyError('policy must be a RetentionPolicy')
    return policy


def evaluate_retention_records(records, *, category, policy, now=None):
    """Pure evaluation of supplied records for one category; no I/O or mutation.

    Expiry is based on the category timestamp field (readings: ``measured_at``;
    feedback/documents: ``created_at``). A record is ``expired`` when its aware
    timestamp is at or before ``now - days``. Missing/naive/invalid timestamps
    and future timestamps are retained, never eligible for deletion. When the
    category is disabled (``days is None``), all records are retained with
    reason ``policy_disabled`` and timestamps are not evaluated.
    """
    _require_policy(policy)
    if category not in RETENTION_CATEGORIES:
        raise RetentionPolicyError('Unknown retention category')
    current = _normalize_now(now)
    days = policy.days_for(category)
    enabled = days is not None
    cutoff = current - timedelta(days=days) if enabled else None
    timestamp_field = TIMESTAMP_FIELDS[category]
    try:
        supplied = list(records)
    except TypeError:
        raise RetentionPolicyError('records must be an iterable of objects') from None
    counts = {
        'total': 0,
        'expired': 0,
        'retained': 0,
        'invalid_timestamp': 0,
        'future_timestamp': 0,
    }
    results = []
    for index, record in enumerate(supplied):
        if not isinstance(record, dict):
            raise RetentionPolicyError('Retention records must be JSON objects')
        counts['total'] += 1
        record_id = record.get('id')
        if not isinstance(record_id, str) or not record_id:
            record_id = None
        if not enabled:
            status, reason, age_seconds = 'retained', 'policy_disabled', None
            counts['retained'] += 1
        else:
            instant = _parse_record_instant(record.get(timestamp_field))
            if instant is None:
                status, reason, age_seconds = 'retained', 'invalid_timestamp', None
                counts['invalid_timestamp'] += 1
                counts['retained'] += 1
            else:
                age_seconds = (current - instant).total_seconds()
                if instant > current:
                    status, reason = 'retained', 'future_timestamp'
                    counts['future_timestamp'] += 1
                    counts['retained'] += 1
                elif instant <= cutoff:
                    status, reason = 'expired', 'at_or_before_retention_cutoff'
                    counts['expired'] += 1
                else:
                    status, reason = 'retained', 'within_retention_window'
                    counts['retained'] += 1
        results.append({
            'index': index,
            'record_id': record_id,
            'timestamp_field': timestamp_field,
            'status': status,
            'reason': reason,
            'eligible': status == 'expired',
            'age_seconds': age_seconds,
        })
    return {
        'category': category,
        'enabled': enabled,
        'cutoff': _format_instant(cutoff) if cutoff is not None else None,
        'records': results,
        'counts': counts,
    }


def _require_auth_tenant(principal, auth):
    if auth is None or not hasattr(auth, 'require_tenant'):
        raise ValueError('auth TenantAuthStore is required for tenant retention')
    requested = principal.get('tenant_id') if isinstance(principal, dict) else None
    validated = auth.require_tenant(principal, requested)
    tenant_id = validated.get('tenant_id') if isinstance(validated, dict) else None
    if not isinstance(tenant_id, str) or not tenant_id:
        raise RetentionScopeError(
            'Authenticated tenant principal is required for retention')
    return tenant_id


def _assert_own_tenant_rows(rows, tenant_id, source):
    for row in rows:
        if not isinstance(row, dict):
            raise RetentionScopeError(
                f'Retention scope violation: {source} returned a non-object row; refused')
        if row.get('tenant_id') != tenant_id:
            raise RetentionScopeError(
                f'Retention scope violation: {source} returned a row outside the '
                'authenticated tenant; refused')


def _collect_pages(fetch, source):
    rows = []
    offset = 0
    while True:
        page = fetch(offset)
        if page is None:
            break
        page = list(page)
        if not page:
            break
        rows.extend(page)
        if len(rows) > MAX_ROWS_PER_SOURCE:
            raise RetentionError(
                f'{source} retention scan exceeds the {MAX_ROWS_PER_SOURCE} row safety limit')
        if len(page) < PAGE_SIZE:
            break
        offset += len(page)
    return rows


def _read_readings(pilot_store, tenant_id):
    if pilot_store is None or not callable(getattr(pilot_store, 'export_readings', None)):
        raise RetentionError(
            'pilot_store with export_readings is required when reading retention is enabled')
    rows = list(pilot_store.export_readings(tenant_id))
    _assert_own_tenant_rows(rows, tenant_id, 'pilot_readings')
    return rows


def _read_feedback(feedback_store, tenant_id):
    if feedback_store is None or not callable(getattr(feedback_store, 'list_feedback', None)):
        raise RetentionError(
            'feedback_store with list_feedback is required when feedback retention is enabled')
    rows = _collect_pages(
        lambda offset: feedback_store.list_feedback(
            tenant_id, limit=PAGE_SIZE, offset=offset),
        'pilot_feedback')
    _assert_own_tenant_rows(rows, tenant_id, 'pilot_feedback')
    return rows


def _read_documents(document_store, tenant_id):
    if document_store is None or not callable(getattr(document_store, 'list_uploads', None)):
        raise RetentionError(
            'document_store with list_uploads is required when document retention is enabled')
    method = document_store.list_uploads
    try:
        parameter_names = set(inspect.signature(method).parameters)
    except (TypeError, ValueError):
        parameter_names = set()
    if {'limit', 'offset'}.issubset(parameter_names):
        rows = _collect_pages(
            lambda offset: method(tenant_id, limit=PAGE_SIZE, offset=offset),
            'pilot_document_uploads')
    else:
        rows = list(method(tenant_id))
        if len(rows) > MAX_ROWS_PER_SOURCE:
            raise RetentionError(
                'pilot_document_uploads retention scan exceeds the '
                f'{MAX_ROWS_PER_SOURCE} row safety limit')
    _assert_own_tenant_rows(rows, tenant_id, 'pilot_document_uploads')
    return rows


def _require_record_id(value, label):
    if (not isinstance(value, str) or not value or len(value) > MAX_PLAN_ID_LENGTH
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise RetentionError(f'Retention record is missing a valid {label}')
    return value


def _require_plan_id(value, label):
    try:
        return _require_record_id(value, label)
    except RetentionError:
        raise RetentionPlanError(f'Retention plan has an invalid {label}') from None


def _plan_digest(body):
    try:
        raw = json.dumps(body, sort_keys=True, separators=(',', ':'),
                         ensure_ascii=True, allow_nan=False).encode('utf-8')
    except (TypeError, ValueError, OverflowError):
        raise RetentionPlanError('Retention plan is not canonical finite JSON') from None
    return hashlib.sha256(raw).hexdigest()


def _empty_category_evaluation(category):
    return {
        'enabled': False,
        'cutoff': None,
        'total': 0,
        'expired': 0,
        'retained': 0,
        'invalid_timestamp': 0,
        'future_timestamp': 0,
        'timestamp_field': TIMESTAMP_FIELDS[category],
    }


def _category_evaluation(evaluation):
    counts = evaluation['counts']
    return {
        'enabled': evaluation['enabled'],
        'cutoff': evaluation['cutoff'],
        'total': counts['total'],
        'expired': counts['expired'],
        'retained': counts['retained'],
        'invalid_timestamp': counts['invalid_timestamp'],
        'future_timestamp': counts['future_timestamp'],
        'timestamp_field': TIMESTAMP_FIELDS[evaluation['category']],
    }


def build_retention_plan(
        principal, *, auth, policy, pilot_store=None, feedback_store=None,
        document_store=None, now=None):
    """Build a read-only own-tenant deletion plan (dry-run) for an explicit policy.

    Requires an authenticated principal validated by ``auth.require_tenant``;
    tenant id is never accepted from a caller argument. Never mutates any
    store. ``plan['dry_run']`` is always True and the plan carries a canonical
    ``plan_sha256`` digest over all other plan fields.
    """
    _require_policy(policy)
    current = _normalize_now(now)
    tenant_id = _require_auth_tenant(principal, auth)

    evaluated = {}
    actions = []
    deferred = []
    for category in RETENTION_CATEGORIES:
        if policy.days_for(category) is None:
            evaluated[category] = _empty_category_evaluation(category)
            continue
        if category == 'readings':
            rows = _read_readings(pilot_store, tenant_id)
        elif category == 'feedback':
            rows = _read_feedback(feedback_store, tenant_id)
        else:
            rows = _read_documents(document_store, tenant_id)
        result = evaluate_retention_records(
            rows, category=category, policy=policy, now=current)
        evaluated[category] = _category_evaluation(result)
        outcome_by_index = {item['index']: item for item in result['records']}
        if category == 'readings':
            sites = {}
            for index, row in enumerate(rows):
                site_id = _require_record_id(row.get('site_id'), 'site_id')
                record_id = _require_record_id(row.get('id'), 'reading id')
                bucket = sites.setdefault(site_id, {'expired': [], 'retained': 0})
                if outcome_by_index[index]['eligible']:
                    bucket['expired'].append(record_id)
                else:
                    bucket['retained'] += 1
            for site_id in sorted(sites):
                bucket = sites[site_id]
                expired_ids = sorted(bucket['expired'])
                if not expired_ids:
                    continue
                if bucket['retained'] == 0:
                    actions.append({
                        'action': 'delete_reading_site',
                        'category': 'readings',
                        'tenant_id': tenant_id,
                        'site_id': site_id,
                        'record_ids': expired_ids,
                        'record_count': len(expired_ids),
                    })
                else:
                    deferred.append({
                        'action': 'delete_reading_site',
                        'category': 'readings',
                        'tenant_id': tenant_id,
                        'site_id': site_id,
                        'expired_record_ids': expired_ids,
                        'expired_count': len(expired_ids),
                        'retained_count': bucket['retained'],
                        'reason': 'per_site_delete_only_partial_expiry',
                    })
        elif category == 'feedback':
            for index, row in enumerate(rows):
                if outcome_by_index[index]['eligible']:
                    record_id = _require_record_id(row.get('id'), 'feedback id')
                    actions.append({
                        'action': 'delete_feedback',
                        'category': 'feedback',
                        'tenant_id': tenant_id,
                        'record_id': record_id,
                    })
        else:
            for index, row in enumerate(rows):
                if outcome_by_index[index]['eligible']:
                    upload_id = _require_record_id(row.get('upload_id'), 'document upload id')
                    actions.append({
                        'action': 'delete_document_upload',
                        'category': 'documents',
                        'tenant_id': tenant_id,
                        'upload_id': upload_id,
                    })

    def action_target(action):
        return (action.get('site_id') or action.get('record_id')
                or action.get('upload_id') or '')

    actions.sort(key=lambda action: (
        action['category'], action['action'], action_target(action)))
    deferred.sort(key=lambda item: (item['category'], item.get('site_id') or ''))

    by_category = {category: 0 for category in RETENTION_CATEGORIES}
    for action in actions:
        count = action['record_count'] if action['action'] == 'delete_reading_site' else 1
        by_category[action['category']] += count
    counts = {
        'planned_actions': len(actions),
        'planned_records': sum(by_category.values()),
        'by_category': by_category,
        'deferred_records': sum(item['expired_count'] for item in deferred),
        'deferred_sites': len(deferred),
    }
    plan = {
        'format': PLAN_FORMAT,
        'version': PLAN_VERSION,
        'dry_run': True,
        'tenant_id': tenant_id,
        'generated_at': _format_instant(current),
        'policy': policy.to_dict(),
        'evaluated': {category: evaluated[category] for category in RETENTION_CATEGORIES},
        'actions': actions,
        'deferred': deferred,
        'counts': counts,
        'protected_categories': [dict(item) for item in _PROTECTED_CATEGORIES],
        'audit_retention': 'append_only_not_modified',
    }
    plan['plan_sha256'] = _plan_digest(plan)
    return plan


def _principal_actor(principal):
    if not isinstance(principal, dict):
        raise RetentionScopeError('Authenticated principal is required')
    actor = principal.get('email')
    if (not isinstance(actor, str) or not actor or len(actor) > 254
            or actor != actor.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in actor)):
        raise RetentionScopeError('Authenticated actor identifier is required')
    return actor


def _validate_plan_for_execution(plan, tenant_id):
    if not isinstance(plan, dict):
        raise RetentionPlanError('Retention plan must be JSON object')
    if plan.get('format') != PLAN_FORMAT or plan.get('version') != PLAN_VERSION:
        raise RetentionPlanError('Unsupported retention plan format or version')
    if plan.get('dry_run') is not True:
        raise RetentionPlanError('Retention plan must be a dry-run plan')
    if plan.get('tenant_id') != tenant_id:
        raise RetentionScopeError(
            'Retention plan is not scoped to the authenticated tenant')
    digest = plan.get('plan_sha256')
    if not isinstance(digest, str) or not _SHA256.match(digest):
        raise RetentionPlanError('Retention plan digest is missing or malformed')
    body = {key: value for key, value in plan.items() if key != 'plan_sha256'}
    computed = _plan_digest(body)
    if not hmac.compare_digest(computed, digest):
        raise RetentionPlanError('Retention plan integrity check failed')
    actions = plan.get('actions')
    if not isinstance(actions, list):
        raise RetentionPlanError('Retention plan actions must be a list')
    counts = plan.get('counts')
    if not isinstance(counts, dict):
        raise RetentionPlanError('Retention plan counts must be an object')
    if type(counts.get('planned_actions')) is not int or counts['planned_actions'] != len(actions):
        raise RetentionPlanError('Retention plan action count mismatch')
    if type(counts.get('planned_records')) is not int or counts['planned_records'] < 0:
        raise RetentionPlanError('Retention plan record count is invalid')
    for field in ('deferred_records', 'deferred_sites'):
        value = counts.get(field, 0)
        if type(value) is not int or value < 0:
            raise RetentionPlanError('Retention plan deferred count is invalid')
    plan_policy = plan.get('policy')
    if (not isinstance(plan_policy, dict)
            or not isinstance(plan_policy.get('policy_id'), str)
            or not _POLICY_ID.match(plan_policy['policy_id'])):
        raise RetentionPlanError('Retention plan policy is invalid')
    seen = set()
    planned_records = 0
    for action in actions:
        if not isinstance(action, dict):
            raise RetentionPlanError('Retention plan action must be an object')
        if action.get('tenant_id') != tenant_id:
            raise RetentionScopeError(
                'Retention plan contains an action outside the authenticated tenant')
        kind = action.get('action')
        category = action.get('category')
        if kind == 'delete_reading_site':
            if category != 'readings':
                raise RetentionPlanError('Reading action has wrong category')
            site_id = _require_plan_id(action.get('site_id'), 'site_id')
            record_ids = action.get('record_ids')
            if not isinstance(record_ids, list) or not record_ids:
                raise RetentionPlanError('Reading action record_ids must be a non-empty list')
            clean_ids = [_require_plan_id(value, 'record_id') for value in record_ids]
            if len(set(clean_ids)) != len(clean_ids):
                raise RetentionPlanError('Reading action has duplicate record_ids')
            if (type(action.get('record_count')) is not int
                    or action['record_count'] != len(clean_ids)):
                raise RetentionPlanError('Reading action record_count mismatch')
            key = ('readings', site_id)
            count = len(clean_ids)
        elif kind == 'delete_feedback':
            if category != 'feedback':
                raise RetentionPlanError('Feedback action has wrong category')
            record_id = _require_plan_id(action.get('record_id'), 'feedback record_id')
            key = ('feedback', record_id)
            count = 1
        elif kind == 'delete_document_upload':
            if category != 'documents':
                raise RetentionPlanError('Document action has wrong category')
            upload_id = _require_plan_id(action.get('upload_id'), 'upload_id')
            key = ('documents', upload_id)
            count = 1
        else:
            raise RetentionPlanError('Unknown retention plan action')
        if key in seen:
            raise RetentionPlanError('Retention plan contains a duplicate action target')
        seen.add(key)
        planned_records += count
    if counts['planned_records'] != planned_records:
        raise RetentionPlanError('Retention plan planned_records mismatch')
    return actions


def _zero_counts():
    return {'readings': 0, 'feedback': 0, 'documents': 0, 'total': 0}


def _feedback_path(feedback_store):
    path = getattr(feedback_store, 'path', None)
    if path is None or str(path) == ':memory:':
        raise RetentionExecutionError(
            'feedback_store must be a file-backed SQLite store for retention deletion')
    candidate = Path(path)
    if not candidate.is_file() or candidate.is_symlink():
        raise RetentionExecutionError(
            'feedback_store SQLite file is unavailable for retention deletion')
    return candidate


def _preflight_feedback_table(path):
    connection = None
    try:
        connection = sqlite3.connect(str(path), timeout=5)
        connection.execute('PRAGMA busy_timeout=5000')
        columns = {row[1] for row in connection.execute(
            'PRAGMA table_info(pilot_feedback)').fetchall()}
        if not {'id', 'tenant_id'}.issubset(columns):
            raise RetentionExecutionError(
                'feedback_store SQLite schema is missing pilot_feedback; nothing deleted')
    except RetentionExecutionError:
        raise
    except sqlite3.Error:
        raise RetentionExecutionError(
            'feedback_store SQLite database is unreadable; nothing deleted') from None
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass


def _target_key(action):
    if action['action'] == 'delete_reading_site':
        return action['site_id']
    if action['action'] == 'delete_feedback':
        return action['record_id']
    return action['upload_id']


def execute_retention_plan(
        plan, principal, *, auth, pilot_store=None, feedback_store=None,
        document_store=None, now=None):
    """Execute a dry-run plan after re-validating auth, digest, state and stores.

    Re-running an already-applied plan is idempotent: absent records become
    ``already_applied`` with zero deletions/errors and no new audit event.
    """
    current = _normalize_now(now)
    tenant_id = _require_auth_tenant(principal, auth)
    actions = _validate_plan_for_execution(plan, tenant_id)
    deleted = _zero_counts()
    already_deleted = _zero_counts()

    reading_actions = [a for a in actions if a['action'] == 'delete_reading_site']
    feedback_actions = [a for a in actions if a['action'] == 'delete_feedback']
    document_actions = [a for a in actions if a['action'] == 'delete_document_upload']

    # Validate all required capabilities and preflight state before any mutation.
    actor = None
    reading_states = {}
    if reading_actions:
        actor = _principal_actor(principal)
        if (pilot_store is None
                or not callable(getattr(pilot_store, 'export_readings', None))
                or not callable(getattr(pilot_store, 'delete_site_readings', None))):
            raise RetentionExecutionError(
                'pilot_store with export_readings/delete_site_readings is required '
                'to execute planned reading deletions')
        for action in reading_actions:
            site_id = action['site_id']
            expected = sorted(action['record_ids'])
            current_rows = list(pilot_store.export_readings(tenant_id, site_id))
            _assert_own_tenant_rows(current_rows, tenant_id, 'pilot_readings')
            current_ids = sorted(
                _require_record_id(row.get('id'), 'reading id')
                for row in current_rows)
            if not current_ids:
                reading_states[site_id] = 'already_applied'
            elif current_ids == expected:
                reading_states[site_id] = 'delete'
            else:
                raise RetentionPlanStale(
                    'Planned reading-site deletion is stale because the tenant site '
                    'readings changed since the dry run; no records were deleted')
    feedback_path = None
    if feedback_actions:
        if feedback_store is None:
            raise RetentionExecutionError(
                'feedback_store is required to execute planned feedback deletions')
        feedback_path = _feedback_path(feedback_store)
        _preflight_feedback_table(feedback_path)
    if document_actions:
        if (document_store is None
                or not callable(getattr(document_store, 'delete_upload', None))):
            raise RetentionExecutionError(
                'document_store with delete_upload is required to execute planned '
                'document deletions')

    action_results = {}
    # Feedback exact-ID deletion runs in one immediate transaction, tenant-scoped.
    if feedback_actions:
        connection = None
        try:
            connection = sqlite3.connect(str(feedback_path), timeout=5)
            connection.execute('PRAGMA busy_timeout=5000')
            connection.execute('BEGIN IMMEDIATE')
            for action in feedback_actions:
                cursor = connection.execute(
                    'DELETE FROM pilot_feedback WHERE tenant_id=? AND id=?',
                    (tenant_id, action['record_id']))
                rowcount = cursor.rowcount if isinstance(cursor.rowcount, int) else 0
                action_results[id(action)] = {
                    'status': 'deleted' if rowcount > 0 else 'already_applied',
                    'deleted_count': 1 if rowcount > 0 else 0,
                    'already_deleted_count': 0 if rowcount > 0 else 1,
                }
            connection.commit()
        except sqlite3.Error:
            if connection is not None:
                try:
                    connection.rollback()
                except Exception:
                    pass
            raise RetentionExecutionError(
                'Feedback retention deletion failed; no feedback records were deleted') from None
        finally:
            if connection is not None:
                try:
                    connection.close()
                except Exception:
                    pass
        for action in feedback_actions:
            result = action_results[id(action)]
            if result['deleted_count']:
                deleted['feedback'] += result['deleted_count']
            else:
                already_deleted['feedback'] += result['already_deleted_count']

    # Document metadata deletion uses the existing tenant-scoped store method.
    for action in document_actions:
        removed = bool(document_store.delete_upload(tenant_id, action['upload_id']))
        result = {
            'status': 'deleted' if removed else 'already_applied',
            'deleted_count': 1 if removed else 0,
            'already_deleted_count': 0 if removed else 1,
        }
        action_results[id(action)] = result
        if removed:
            deleted['documents'] += 1
        else:
            already_deleted['documents'] += 1

    # Reading site deletion uses the existing atomic method; state was preflighted.
    for action in reading_actions:
        site_id = action['site_id']
        if reading_states[site_id] == 'already_applied':
            result = {
                'status': 'already_applied',
                'deleted_count': 0,
                'already_deleted_count': action['record_count'],
            }
        else:
            count = pilot_store.delete_site_readings(
                tenant_id, site_id, actor=actor)
            if type(count) is not int or count != action['record_count']:
                raise RetentionExecutionError(
                    'Reading retention deletion count did not match the approved '
                    'plan; review tenant audit history')
            result = {
                'status': 'deleted',
                'deleted_count': count,
                'already_deleted_count': 0,
            }
        action_results[id(action)] = result
        if result['deleted_count']:
            deleted['readings'] += result['deleted_count']
        else:
            already_deleted['readings'] += result['already_deleted_count']

    deleted['total'] = deleted['readings'] + deleted['feedback'] + deleted['documents']
    already_deleted['total'] = (
        already_deleted['readings'] + already_deleted['feedback']
        + already_deleted['documents'])
    planned_records = plan['counts']['planned_records']
    if deleted['total'] > 0:
        status = 'executed'
        idempotent_replay = False
    elif planned_records > 0 and already_deleted['total'] == planned_records:
        status = 'already_applied'
        idempotent_replay = True
    elif planned_records == 0:
        status = 'noop'
        idempotent_replay = False
    else:
        raise RetentionExecutionError(
            'Retention execution state did not match the approved plan counts')

    receipt_actions = []
    for action in actions:
        result = action_results[id(action)]
        item = {
            'action': action['action'],
            'category': action['category'],
            'status': result['status'],
            'deleted_count': result['deleted_count'],
            'already_deleted_count': result['already_deleted_count'],
        }
        key_name = {
            'delete_reading_site': 'site_id',
            'delete_feedback': 'record_id',
            'delete_document_upload': 'upload_id',
        }[action['action']]
        item[key_name] = _target_key(action)
        receipt_actions.append(item)

    receipt = {
        'format': RECEIPT_FORMAT,
        'version': RECEIPT_VERSION,
        'tenant_id': tenant_id,
        'policy_id': plan['policy']['policy_id'],
        'plan_sha256': plan['plan_sha256'],
        'executed_at': _format_instant(current),
        'dry_run': False,
        'executed': True,
        'status': status,
        'idempotent_replay': idempotent_replay,
        'deleted': deleted,
        'already_deleted': already_deleted,
        'deferred_records': plan['counts'].get('deferred_records', 0),
        'deferred_sites': plan['counts'].get('deferred_sites', 0),
        'actions': receipt_actions,
    }
    if deleted['total'] > 0:
        receipt['audit_events'] = [build_retention_audit_event(plan, receipt)]
    else:
        receipt['audit_events'] = []
    return receipt


def _safe_count(value):
    if type(value) is not int or value < 0:
        raise RetentionPlanError('Retention count is invalid')
    return value


def _count_bundle(value):
    if not isinstance(value, dict):
        raise RetentionPlanError('Retention count bundle is invalid')
    return {
        'readings': _safe_count(value.get('readings')),
        'feedback': _safe_count(value.get('feedback')),
        'documents': _safe_count(value.get('documents')),
        'total': _safe_count(value.get('total')),
    }


def build_retention_audit_event(plan, receipt):
    """Return a fixed-schema, count-only audit-event payload with no secrets.

    Deliberately excludes record/site/upload ids, timestamps per record,
    filenames, feedback text, reading values, actor email, passwords, hashes
    and tokens; text fields are also secret-pattern sanitized.
    """
    if not isinstance(plan, dict) or plan.get('format') != PLAN_FORMAT:
        raise RetentionPlanError('Retention plan is required to build audit event')
    if not isinstance(receipt, dict) or receipt.get('format') != RECEIPT_FORMAT:
        raise RetentionPlanError('Retention execution receipt is required')
    if receipt.get('tenant_id') != plan.get('tenant_id'):
        raise RetentionScopeError('Retention receipt tenant does not match plan')
    if receipt.get('plan_sha256') != plan.get('plan_sha256'):
        raise RetentionPlanError('Retention receipt does not match plan digest')
    status = receipt.get('status')
    if status not in ('executed', 'already_applied', 'noop'):
        raise RetentionPlanError('Retention receipt status is invalid')
    policy = plan.get('policy') if isinstance(plan.get('policy'), dict) else {}
    counts = plan.get('counts') if isinstance(plan.get('counts'), dict) else {}
    digest = plan.get('plan_sha256')
    if not isinstance(digest, str) or not _SHA256.match(digest):
        raise RetentionPlanError('Retention plan digest is invalid')
    return {
        'format': AUDIT_EVENT_FORMAT,
        'version': AUDIT_EVENT_VERSION,
        'action': AUDIT_ACTION,
        'tenant_id': _sanitize_text(plan.get('tenant_id')),
        'policy_id': _sanitize_text(policy.get('policy_id')),
        'plan_sha256': digest,
        'executed_at': _sanitize_text(receipt.get('executed_at')),
        'status': status,
        'deleted': _count_bundle(receipt.get('deleted')),
        'already_deleted': _count_bundle(receipt.get('already_deleted')),
        'planned_actions': _safe_count(counts.get('planned_actions', 0)),
        'planned_records': _safe_count(counts.get('planned_records', 0)),
        'deferred_records': _safe_count(receipt.get('deferred_records', 0)),
        'deferred_sites': _safe_count(receipt.get('deferred_sites', 0)),
        'categories': list(RETENTION_CATEGORIES),
        'protected_categories': list(PROTECTED_CATEGORY_NAMES),
        'audit_retention': 'append_only_not_modified',
        'includes_record_contents': False,
        'includes_sensitive_values': False,
    }


__all__ = [
    'RETENTION_CATEGORIES',
    'TIMESTAMP_FIELDS',
    'PROTECTED_CATEGORY_NAMES',
    'PLAN_FORMAT',
    'PLAN_VERSION',
    'RECEIPT_FORMAT',
    'RECEIPT_VERSION',
    'AUDIT_EVENT_FORMAT',
    'AUDIT_EVENT_VERSION',
    'AUDIT_ACTION',
    'PAGE_SIZE',
    'MAX_ROWS_PER_SOURCE',
    'MAX_RETENTION_DAYS',
    'MAX_PLAN_ID_LENGTH',
    'REDACTED',
    'RetentionError',
    'RetentionPolicyError',
    'RetentionScopeError',
    'RetentionPlanError',
    'RetentionPlanStale',
    'RetentionExecutionError',
    'RetentionPolicy',
    'evaluate_retention_records',
    'build_retention_plan',
    'execute_retention_plan',
    'build_retention_audit_event',
]

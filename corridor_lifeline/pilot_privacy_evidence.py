"""Tenant-scoped deterministic pilot privacy evidence summary backend (A450).

Audit of existing backend modules before adding this module (2026-12-22):
- ``pilot_deletion_requests.py`` (A326) stores tenant-scoped deletion request
  workflow state/events; ``pilot_export_requests.py`` (A330) stores tenant
  export-request lifecycle/events; ``pilot_retention.py`` (A304) provides
  explicit ``RetentionPolicy`` and pure ``evaluate_retention_records`` but no
  persistent policy store; ``pilot_consent_registry.py`` (A335) stores tenant
  consent documents/acknowledgements/withdrawals; ``tenant_audit.py`` (A293)
  stores tenant-scoped generic audit events; ``pilot_legal_holds.py`` (A342)
  stores tenant legal holds and hold audit events. ``pilot_audit_integrity.py``
  (A331), ``tenant_export_bundle.py`` (A297), ``pilot_data_residency.py``
  (A334) and ``pilot_access_reviews.py`` (A348) cover related integrity/export/
  residency/review capabilities distinct from this redacted evidence pack.
- No existing module composes these primitives into one deterministic,
  tenant-scoped privacy-evidence summary. This module imports and calls their
  public read/evaluation primitives only; it does not edit them, duplicate
  their state machines, open raw SQLite tables, or write/mutate any store.
  It performs no export, deletion, restoration, network, provider, email or
  external call.

Public contract:
- ``EVIDENCE_FORMAT = 'atlasiq-pilot-privacy-evidence'``,
  ``EVIDENCE_VERSION = 1`` and error classes ``PrivacyEvidenceError`` (base),
  ``PrivacyEvidenceValidationError`` (status 422) and
  ``PrivacyEvidenceStorageError`` (status 503). Errors are fixed secret-free
  messages and never echo caller input, paths, ids, values or exception text.
- ``PilotPrivacyEvidenceBuilder(*, deletion_requests=None, export_requests=None,
  consent_registry=None, tenant_audit=None, legal_holds=None,
  retention_policy=None, retention_records=None, now=None)`` and convenience
  ``build_privacy_evidence(tenant_id, **options)``. Missing/None components
  are not invented as zeros: each unavailable section has ``available=False``,
  a fixed ``gap`` label, ``total=None``, ``states=None`` and null timestamps,
  and is listed in top-level ``gaps``. ``retention_policy`` is an existing
  ``pilot_retention.RetentionPolicy``; ``retention_records`` is an optional
  mapping of category -> caller-supplied own-tenant synthetic records, evaluated
  by the imported ``evaluate_retention_records`` per category (missing category
  records are marked unavailable, never assumed empty). Legal-hold summary is
  optional and uses ``pilot_legal_holds.PilotLegalHoldStore`` when supplied.
- Output is deterministic plain JSON-safe data: format/version, tenant_id,
  generated_at (UTC ISO microseconds from an injected clock/explicit aware
  timestamp), redaction policy metadata, sections (deletion_requests,
  export_requests, retention, consent, audit, legal_holds), sorted gap labels
  and honesty flags. Every section contains only counts, states, aggregate UTC
  timestamps and fixed gap labels. It never includes request/hold/
  acknowledgement/document ids, actors/emails, reasons/notes, document types/
  versions, resource ids, audit detail/entity ids, filenames, secrets, paths,
  raw readings or other personal data values. The audit section explicitly
  labels tenant-scoped chain verification unavailable because existing
  ``TenantAuditLog.verify_chain()`` is global across tenants; no cross-tenant
  row/count is read or exposed.
- Strict tenant scoping: every primitive call passes the validated requested
  tenant_id only; same identifiers/states may exist independently across
  tenants and foreign rows never appear in counts/states/timestamps/gaps.
- Synthetic local SQLite fixtures only. Evidence is a redacted summary, not a
  legal/compliance/certification opinion or deletion/export execution.
  **NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
import json
import math
import re

from .pilot_consent_registry import (
    ACK_STATUSES,
    PilotConsentRegistry,
)
from .pilot_deletion_requests import (
    DELETION_CATEGORIES,
    EVENT_TYPES as DELETION_EVENT_TYPES,
    PilotDeletionRequestStore,
    REQUEST_STATUSES as DELETION_REQUEST_STATUSES,
)
from .pilot_export_requests import (
    EVENT_ACTIONS as EXPORT_EVENT_ACTIONS,
    EXPORT_DATASETS,
    LIFECYCLE_STATES as EXPORT_LIFECYCLE_STATES,
    PilotExportRequestRegistry,
)
from .pilot_legal_holds import (
    HOLD_REASON_CODES,
    HOLD_SCOPES,
    PilotLegalHoldStore,
)
from .pilot_retention import (
    RETENTION_CATEGORIES,
    RetentionError,
    RetentionPolicy,
    evaluate_retention_records,
)
from .tenant_audit import TenantAuditLog

EVIDENCE_FORMAT = 'atlasiq-pilot-privacy-evidence'
EVIDENCE_VERSION = 1
DEFAULT_PAGE_SIZE = 500
MAX_PAGE_OFFSET = 100000
MAX_TENANT_ID_LENGTH = 200
REDACTION_NOTICE = (
    'Counts, states, UTC timestamps and fixed gap labels only; no personal '
    'data values, identifiers, actors, reasons, notes or raw record content.'
)
HONESTY_NOTICE = (
    'Redacted deterministic evidence summary only; not a legal, compliance or '
    'certification opinion; no deletion/export is performed; NOT YET READY FOR PILOTS.'
)
AUDIT_INTEGRITY_GAP = (
    'tenant_scoped_chain_verification_not_exposed_by_audit_primitive'
)
EXECUTION_WINDOW_STATES = ('unscheduled', 'before_window', 'open', 'closed')

_SECRET_TEXT = re.compile(
    r'(?i)(?:\b(?:password|passwd|passphrase|secret|token|cookie|authorization|'
    r'credential|csrf|api[_-]?key|apikey|private[_-]?key|access[_-]?key|'
    r'session|otp|bearer|signature)\s*[:=])|^\s*bearer\s+\S+|'
    r'(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|'
    r'pbkdf2_sha256\$[0-9]+\$|-----BEGIN [A-Z ]*PRIVATE KEY-----|'
    r'\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-|whsec_|atlk_|otc_|'
    r'atli_inv_)[A-Za-z0-9._~+/=-]{4,}'
)
_UNSET = object()


class PrivacyEvidenceError(ValueError):
    """Fixed, secret-free privacy evidence error base."""

    status = 400
    code = 'privacy_evidence_error'

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class PrivacyEvidenceValidationError(PrivacyEvidenceError):
    status = 422
    code = 'privacy_evidence_validation_error'


class PrivacyEvidenceStorageError(PrivacyEvidenceError):
    status = 503
    code = 'privacy_evidence_storage_unavailable'


def _clean_tenant_id(value):
    if (not isinstance(value, str) or not value
            or len(value) > MAX_TENANT_ID_LENGTH
            or value != value.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in value)
            or _SECRET_TEXT.search(value)):
        raise PrivacyEvidenceValidationError('A valid tenant_id is required')
    return value


def _resolve_moment(value):
    if value is _UNSET or value is None:
        parsed = datetime.now(timezone.utc)
    else:
        candidate = value
        if callable(candidate):
            try:
                candidate = candidate()
            except Exception:
                raise PrivacyEvidenceValidationError(
                    'Evidence time source is invalid') from None
        try:
            if isinstance(candidate, datetime):
                parsed = candidate
            elif isinstance(candidate, str):
                if not candidate or len(candidate) > 80:
                    raise ValueError
                parsed = datetime.fromisoformat(
                    candidate.replace('Z', '+00:00'))
            elif (isinstance(candidate, (int, float))
                  and not isinstance(candidate, bool)):
                number = float(candidate)
                if not math.isfinite(number):
                    raise ValueError
                parsed = datetime.fromtimestamp(number, timezone.utc)
            else:
                raise ValueError
        except (ValueError, TypeError, OverflowError, OSError):
            raise PrivacyEvidenceValidationError(
                'Evidence time must be a timezone-aware timestamp') from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise PrivacyEvidenceValidationError(
            'Evidence time must be a timezone-aware timestamp')
    try:
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise PrivacyEvidenceValidationError(
            'Evidence time must be a timezone-aware timestamp') from None


def _parse_timestamp(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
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


def _iso(parsed):
    return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _timestamp_range(values):
    parsed = [item for item in (_parse_timestamp(value) for value in values)
              if item is not None]
    if not parsed:
        return None, None
    return _iso(min(parsed)), _iso(max(parsed))


def _require_primitive(store, method, label):
    if store is None:
        return False
    if not callable(getattr(store, method, None)):
        raise PrivacyEvidenceValidationError(
            label + ' primitive is invalid')
    return True


def _call_primitive(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except PrivacyEvidenceError:
        raise
    except RetentionError:
        raise PrivacyEvidenceValidationError(
            'Retention evidence input is invalid') from None
    except Exception:
        raise PrivacyEvidenceStorageError(
            'Privacy evidence primitive storage unavailable') from None


def _paginate(fetch, *, list_key=None):
    """Read all own-tenant rows through a bounded public primitive call."""
    items = []
    offset = 0
    while offset <= MAX_PAGE_OFFSET:
        page = _call_primitive(fetch, limit=DEFAULT_PAGE_SIZE, offset=offset)
        if isinstance(page, Mapping) and list_key is not None:
            page = page.get(list_key, [])
        if not isinstance(page, (list, tuple)):
            raise PrivacyEvidenceStorageError(
                'Privacy evidence primitive returned an invalid page')
        items.extend(page)
        if len(page) < DEFAULT_PAGE_SIZE:
            return items
        offset += DEFAULT_PAGE_SIZE
    raise PrivacyEvidenceStorageError(
        'Privacy evidence primitive pagination limit reached')


def _unavailable_section(gap):
    return {
        'available': False,
        'gap': gap,
        'total': None,
        'states': None,
        'timestamps': {'earliest': None, 'latest': None},
    }


class PilotPrivacyEvidenceBuilder:
    """Read-only composer for the existing tenant privacy primitives."""

    def __init__(self, *, deletion_requests=None, export_requests=None,
                 consent_registry=None, tenant_audit=None, legal_holds=None,
                 retention_policy=None, retention_records=None, now=None):
        if deletion_requests is not None and not callable(
                getattr(deletion_requests, 'list_requests', None)):
            raise PrivacyEvidenceValidationError(
                'deletion_requests primitive is invalid')
        if export_requests is not None and not callable(
                getattr(export_requests, 'list_requests', None)):
            raise PrivacyEvidenceValidationError(
                'export_requests primitive is invalid')
        if consent_registry is not None and not callable(
                getattr(consent_registry, 'list_acknowledgements', None)):
            raise PrivacyEvidenceValidationError(
                'consent_registry primitive is invalid')
        if tenant_audit is not None and not callable(
                getattr(tenant_audit, 'query', None)):
            raise PrivacyEvidenceValidationError(
                'tenant_audit primitive is invalid')
        if legal_holds is not None and not callable(
                getattr(legal_holds, 'list_holds', None)):
            raise PrivacyEvidenceValidationError(
                'legal_holds primitive is invalid')
        if retention_policy is not None and not isinstance(
                retention_policy, RetentionPolicy):
            raise PrivacyEvidenceValidationError(
                'retention_policy must be a RetentionPolicy')
        if retention_records is not None and not isinstance(
                retention_records, Mapping):
            raise PrivacyEvidenceValidationError(
                'retention_records must be a mapping')
        self.deletion_requests = deletion_requests
        self.export_requests = export_requests
        self.consent_registry = consent_registry
        self.tenant_audit = tenant_audit
        self.legal_holds = legal_holds
        self.retention_policy = retention_policy
        self.retention_records = ({} if retention_records is None
                                  else dict(retention_records))
        self._now = now

    def _deletion_section(self, tenant_id, moment, gaps):
        section_name = 'deletion_requests'
        if not _require_primitive(self.deletion_requests, 'list_requests',
                                  'deletion_requests'):
            gaps.append({'section': section_name, 'state': 'unavailable',
                         'gap': 'deletion_request_store_not_configured'})
            result = _unavailable_section('deletion_request_store_not_configured')
            result.update({
                'categories': None, 'legal_hold_active': None,
                'events': None, 'execution': None,
            })
            return result
        requests = _paginate(
            lambda limit, offset: self.deletion_requests.list_requests(
                tenant_id, limit=limit, offset=offset))
        events = _paginate(
            lambda limit, offset: self.deletion_requests.list_audit_events(
                tenant_id, limit=limit, offset=offset))
        states = {name: 0 for name in DELETION_REQUEST_STATUSES}
        categories = {name: 0 for name in DELETION_CATEGORIES}
        event_states = {name: 0 for name in DELETION_EVENT_TYPES}
        window_states = {name: 0 for name in EXECUTION_WINDOW_STATES}
        eligible = 0
        legal_hold_active = 0
        created_values = []
        updated_values = []
        for record in requests:
            status = record.get('status')
            if status in states:
                states[status] += 1
            for category in record.get('categories') or ():
                if category in categories:
                    categories[category] += 1
            if record.get('legal_hold'):
                legal_hold_active += 1
            created_values.append(record.get('created_at'))
            updated_values.append(record.get('updated_at'))
            request_id = record.get('request_id')
            if isinstance(request_id, str):
                status_view = _call_primitive(
                    self.deletion_requests.execution_status,
                    tenant_id, request_id, now=moment)
                window_state = status_view.get('window_state')
                if window_state in window_states:
                    window_states[window_state] += 1
                if status_view.get('eligible') is True:
                    eligible += 1
        event_values = []
        for event in events:
            event_type = event.get('event_type')
            if event_type in event_states:
                event_states[event_type] += 1
            event_values.append(event.get('at'))
        earliest_event, latest_event = _timestamp_range(event_values)
        earliest_created, _ = _timestamp_range(created_values)
        _, latest_updated = _timestamp_range(updated_values)
        return {
            'available': True,
            'gap': None,
            'total': len(requests),
            'states': states,
            'categories': categories,
            'legal_hold_active': legal_hold_active,
            'events': {'total': len(events), 'states': event_states},
            'execution': {'eligible': eligible, 'window_states': window_states},
            'timestamps': {
                'earliest': earliest_event or earliest_created,
                'latest': latest_event or latest_updated,
                'earliest_event_at': earliest_event,
                'latest_event_at': latest_event,
                'earliest_created_at': earliest_created,
                'latest_updated_at': latest_updated,
            },
        }

    def _export_section(self, tenant_id, gaps):
        section_name = 'export_requests'
        if not _require_primitive(self.export_requests, 'list_requests',
                                  'export_requests'):
            gaps.append({'section': section_name, 'state': 'unavailable',
                         'gap': 'export_request_store_not_configured'})
            result = _unavailable_section('export_request_store_not_configured')
            result.update({'datasets': None, 'events': None})
            return result
        requests = _paginate(
            lambda limit, offset: self.export_requests.list_requests(
                tenant_id, limit=limit, offset=offset),
            list_key='items')
        events = _paginate(
            lambda limit, offset: self.export_requests.list_events(
                tenant_id, limit=limit, offset=offset),
            list_key='items')
        states = {name: 0 for name in EXPORT_LIFECYCLE_STATES}
        datasets = {name: 0 for name in EXPORT_DATASETS}
        event_states = {name: 0 for name in EXPORT_EVENT_ACTIONS}
        requested_values = []
        expires_values = []
        for record in requests:
            status = record.get('status')
            if status in states:
                states[status] += 1
            for dataset in record.get('datasets') or ():
                if dataset in datasets:
                    datasets[dataset] += 1
            requested_values.append(record.get('requested_at'))
            expires_values.append(record.get('expires_at'))
        event_values = []
        for event in events:
            action = event.get('action')
            if action in event_states:
                event_states[action] += 1
            event_values.append(event.get('at'))
        earliest_requested, latest_requested = _timestamp_range(requested_values)
        earliest_event, latest_event = _timestamp_range(event_values)
        _, latest_expires = _timestamp_range(expires_values)
        return {
            'available': True,
            'gap': None,
            'total': len(requests),
            'states': states,
            'datasets': datasets,
            'events': {'total': len(events), 'states': event_states},
            'timestamps': {
                'earliest': earliest_requested or earliest_event,
                'latest': latest_expires or latest_event or latest_requested,
                'earliest_requested_at': earliest_requested,
                'latest_requested_at': latest_requested,
                'latest_expires_at': latest_expires,
                'earliest_event_at': earliest_event,
                'latest_event_at': latest_event,
            },
        }

    def _retention_section(self, moment, records, gaps):
        section_name = 'retention'
        if self.retention_policy is None:
            gaps.append({'section': section_name, 'state': 'unavailable',
                         'gap': 'retention_policy_not_configured'})
            categories = {}
            for category in RETENTION_CATEGORIES:
                categories[category] = {
                    'available': False,
                    'gap': 'retention_policy_not_configured',
                    'enabled': None,
                    'retention_days': None,
                    'cutoff': None,
                    'total': None,
                    'states': None,
                }
            return {
                'available': False,
                'gap': 'retention_policy_not_configured',
                'policy': None,
                'categories': categories,
                'aggregate': {
                    'available_categories': [],
                    'unavailable_categories': list(RETENTION_CATEGORIES),
                    'complete': False,
                    'totals': None,
                },
                'timestamps': {'earliest': None, 'latest': None},
            }
        policy = self.retention_policy
        category_results = {}
        available_categories = []
        unavailable_categories = []
        totals = {
            'total': 0, 'expired': 0, 'retained': 0,
            'invalid_timestamp': 0, 'future_timestamp': 0,
        }
        policy_days = {}
        for category in RETENTION_CATEGORIES:
            days = policy.days_for(category)
            policy_days[category] = days
            enabled = days is not None
            cutoff = _call_primitive(policy.cutoff, category, moment)
            cutoff_iso = _iso(cutoff) if cutoff is not None else None
            if category not in records or records.get(category) is None:
                unavailable_categories.append(category)
                gaps.append({
                    'section': section_name, 'category': category,
                    'state': 'unavailable',
                    'gap': 'retention_records_not_supplied',
                })
                category_results[category] = {
                    'available': False,
                    'gap': 'retention_records_not_supplied',
                    'enabled': enabled,
                    'retention_days': days,
                    'cutoff': cutoff_iso,
                    'total': None,
                    'states': None,
                }
                continue
            evaluation = _call_primitive(
                evaluate_retention_records, records.get(category),
                category=category, policy=policy, now=moment)
            counts = evaluation.get('counts') if isinstance(evaluation, Mapping) else None
            if not isinstance(counts, Mapping):
                raise PrivacyEvidenceStorageError(
                    'Privacy evidence primitive returned invalid retention data')
            clean_counts = {key: int(counts.get(key, 0)) for key in totals}
            available_categories.append(category)
            for key in totals:
                totals[key] += clean_counts[key]
            category_results[category] = {
                'available': True,
                'gap': None,
                'enabled': bool(evaluation.get('enabled')),
                'retention_days': days,
                'cutoff': evaluation.get('cutoff'),
                'total': clean_counts['total'],
                'states': {
                    'expired': clean_counts['expired'],
                    'retained': clean_counts['retained'],
                    'invalid_timestamp': clean_counts['invalid_timestamp'],
                    'future_timestamp': clean_counts['future_timestamp'],
                },
            }
        return {
            'available': True,
            'gap': None,
            'policy': {
                'configured': True,
                'enabled_categories': [name for name in RETENTION_CATEGORIES
                                       if policy_days[name] is not None],
                'retention_days': policy_days,
            },
            'categories': category_results,
            'aggregate': {
                'available_categories': available_categories,
                'unavailable_categories': unavailable_categories,
                'complete': not unavailable_categories,
                'totals': totals if available_categories else None,
            },
            'timestamps': {'earliest': None, 'latest': None},
        }

    def _consent_section(self, tenant_id, gaps):
        section_name = 'consent'
        if not _require_primitive(self.consent_registry, 'list_acknowledgements',
                                  'consent_registry'):
            gaps.append({'section': section_name, 'state': 'unavailable',
                         'gap': 'consent_registry_not_configured'})
            result = _unavailable_section('consent_registry_not_configured')
            result.update({'documents': None, 'acknowledgements': None,
                           'withdrawals': None})
            return result
        documents = _call_primitive(
            self.consent_registry.list_documents, tenant_id)
        if not isinstance(documents, (list, tuple)):
            raise PrivacyEvidenceStorageError(
                'Privacy evidence primitive returned invalid consent data')
        versions = _paginate(
            lambda limit, offset: self.consent_registry.list_document_versions(
                tenant_id, limit=limit, offset=offset))
        acknowledgements = _paginate(
            lambda limit, offset: self.consent_registry.list_acknowledgements(
                tenant_id, limit=limit, offset=offset))
        withdrawals = _paginate(
            lambda limit, offset: self.consent_registry.list_withdrawals(
                tenant_id, limit=limit, offset=offset))
        states = {name: 0 for name in ACK_STATUSES}
        ack_values = []
        for record in acknowledgements:
            status = record.get('status')
            if status in states:
                states[status] += 1
            ack_values.append(record.get('acknowledged_at'))
        doc_values = [row.get('updated_at') for row in documents]
        withdrawal_values = [row.get('withdrawn_at') for row in withdrawals]
        earliest_ack, latest_ack = _timestamp_range(ack_values)
        earliest_doc, latest_doc = _timestamp_range(doc_values)
        earliest_withdrawal, latest_withdrawal = _timestamp_range(
            withdrawal_values)
        return {
            'available': True,
            'gap': None,
            'total': len(acknowledgements),
            'documents': {'total': len(documents), 'versions_total': len(versions)},
            'acknowledgements': {'total': len(acknowledgements),
                                  'states': states},
            'withdrawals': {'total': len(withdrawals)},
            'states': states,
            'timestamps': {
                'earliest': earliest_ack or earliest_doc or earliest_withdrawal,
                'latest': latest_withdrawal or latest_ack or latest_doc,
                'earliest_acknowledged_at': earliest_ack,
                'latest_acknowledged_at': latest_ack,
                'earliest_document_updated_at': earliest_doc,
                'latest_document_updated_at': latest_doc,
                'latest_withdrawn_at': latest_withdrawal,
            },
        }

    def _audit_section(self, tenant_id, gaps):
        section_name = 'audit'
        integrity = {
            'available': False,
            'state': 'unavailable',
            'gap': AUDIT_INTEGRITY_GAP,
        }
        gaps.append({'section': section_name, 'category': 'integrity',
                     'state': 'unavailable', 'gap': AUDIT_INTEGRITY_GAP})
        if not _require_primitive(self.tenant_audit, 'query', 'tenant_audit'):
            gaps.append({'section': section_name, 'state': 'unavailable',
                         'gap': 'tenant_audit_log_not_configured'})
            result = _unavailable_section('tenant_audit_log_not_configured')
            result['integrity'] = integrity
            return result
        rows = _paginate(
            lambda limit, offset: self.tenant_audit.query(
                tenant_id, limit=limit, offset=offset))
        actions = {}
        at_values = []
        for row in rows:
            action = row.get('action')
            if isinstance(action, str) and re.fullmatch(
                    r'[a-z][a-z0-9_.:-]{0,63}', action):
                key = ('[REDACTED_ACTION]' if _SECRET_TEXT.search(action)
                       else action)
                actions[key] = actions.get(key, 0) + 1
            at_values.append(row.get('at'))
        earliest, latest = _timestamp_range(at_values)
        return {
            'available': True,
            'gap': None,
            'total': len(rows),
            'states': {key: actions[key] for key in sorted(actions)},
            'integrity': integrity,
            'timestamps': {'earliest': earliest, 'latest': latest},
        }

    def _legal_holds_section(self, tenant_id, gaps):
        section_name = 'legal_holds'
        if not _require_primitive(self.legal_holds, 'list_holds', 'legal_holds'):
            gaps.append({'section': section_name, 'state': 'unavailable',
                         'gap': 'legal_hold_store_not_configured'})
            result = _unavailable_section('legal_hold_store_not_configured')
            result.update({'scopes': None, 'reasons': None, 'events': None})
            return result
        holds = _paginate(
            lambda limit, offset: self.legal_holds.list_holds(
                tenant_id, limit=limit, offset=offset))
        events = _paginate(
            lambda limit, offset: self.legal_holds.list_audit(
                tenant_id, limit=limit, offset=offset))
        states = {'active': 0, 'released': 0}
        scopes = {name: 0 for name in HOLD_SCOPES}
        reasons = {name: 0 for name in HOLD_REASON_CODES}
        placed_values = []
        released_values = []
        for hold in holds:
            status = hold.get('status')
            if status in states:
                states[status] += 1
            scope = hold.get('scope')
            if scope in scopes:
                scopes[scope] += 1
            reason = hold.get('reason_code')
            if reason in reasons:
                reasons[reason] += 1
            placed_values.append(hold.get('placed_at'))
            released_values.append(hold.get('released_at'))
        event_states = {}
        event_values = []
        for event in events:
            action = event.get('action')
            if isinstance(action, str) and re.fullmatch(
                    r'[a-z][a-z0-9_.:-]{0,63}', action):
                event_states[action] = event_states.get(action, 0) + 1
            event_values.append(event.get('at'))
        earliest_placed, latest_placed = _timestamp_range(placed_values)
        earliest_event, latest_event = _timestamp_range(event_values)
        _, latest_released = _timestamp_range(released_values)
        return {
            'available': True,
            'gap': None,
            'total': len(holds),
            'states': states,
            'scopes': scopes,
            'reasons': reasons,
            'events': {'total': len(events),
                       'states': {key: event_states[key]
                                  for key in sorted(event_states)}},
            'timestamps': {
                'earliest': earliest_placed or earliest_event,
                'latest': latest_released or latest_placed or latest_event,
                'earliest_placed_at': earliest_placed,
                'latest_placed_at': latest_placed,
                'latest_released_at': latest_released,
                'earliest_event_at': earliest_event,
                'latest_event_at': latest_event,
            },
        }

    def build(self, tenant_id, *, now=None, retention_records=_UNSET):
        """Build a redacted deterministic own-tenant privacy evidence summary."""
        tenant_id = _clean_tenant_id(tenant_id)
        moment = _resolve_moment(self._now if now is None else now)
        if retention_records is _UNSET:
            records = self.retention_records
        else:
            if retention_records is not None and not isinstance(
                    retention_records, Mapping):
                raise PrivacyEvidenceValidationError(
                    'retention_records must be a mapping')
            records = {} if retention_records is None else dict(retention_records)
        gaps = []
        sections = {
            'deletion_requests': self._deletion_section(
                tenant_id, moment, gaps),
            'export_requests': self._export_section(tenant_id, gaps),
            'retention': self._retention_section(moment, records, gaps),
            'consent': self._consent_section(tenant_id, gaps),
            'audit': self._audit_section(tenant_id, gaps),
            'legal_holds': self._legal_holds_section(tenant_id, gaps),
        }
        return {
            'format': EVIDENCE_FORMAT,
            'version': EVIDENCE_VERSION,
            'tenant_id': tenant_id,
            'generated_at': _iso(moment),
            'deterministic': True,
            'redaction': {
                'personal_data_values_included': False,
                'identifiers_included': False,
                'policy': 'counts_states_timestamps_gap_labels_only',
                'notice': REDACTION_NOTICE,
            },
            'sections': sections,
            'gaps': gaps,
            'honesty': {
                'evidence_only': True,
                'not_legal_or_compliance_certification': True,
                'deletion_performed': False,
                'export_performed': False,
                'external_calls': 0,
                'notice': HONESTY_NOTICE,
            },
        }


def build_privacy_evidence(tenant_id, *, deletion_requests=None,
                           export_requests=None, consent_registry=None,
                           tenant_audit=None, legal_holds=None,
                           retention_policy=None, retention_records=None,
                           now=None):
    """Convenience entry point for a redacted own-tenant evidence summary."""
    builder = PilotPrivacyEvidenceBuilder(
        deletion_requests=deletion_requests,
        export_requests=export_requests,
        consent_registry=consent_registry,
        tenant_audit=tenant_audit,
        legal_holds=legal_holds,
        retention_policy=retention_policy,
        retention_records=retention_records,
        now=now,
    )
    return builder.build(tenant_id)


__all__ = [
    'AUDIT_INTEGRITY_GAP',
    'DEFAULT_PAGE_SIZE',
    'EVIDENCE_FORMAT',
    'EVIDENCE_VERSION',
    'EXECUTION_WINDOW_STATES',
    'HONESTY_NOTICE',
    'PrivacyEvidenceError',
    'PrivacyEvidenceStorageError',
    'PrivacyEvidenceValidationError',
    'PilotPrivacyEvidenceBuilder',
    'REDACTION_NOTICE',
    'build_privacy_evidence',
]

"""A630 pilot closure-to-workflow bridge backend (stdlib only).

Connects a local closure ML record (``corridor_lifeline.closure_ml``) and a
duration prediction to a tenant-scoped pilot workflow case through the public
API of ``corridor_lifeline.pilot_workflow.PilotWorkflowStore`` only. Neither
existing module is edited, and there is no server, frontend, network, live
polling, scheduler, email, sending, spending, dispatch or provider call here.

Contract:
- Input closure must have ``status='open'`` or ``status='reopened'`` (a
  mapping shaped like a ``closure_events`` row / operator JSON) and a stable
  closure id (``closure_id`` or ``id``). The prediction must come from
  ``closure_ml`` and carry ``sample_size`` and the
  ``early_estimate_not_calibrated`` label with ``calibrated=False``; anything
  else is rejected with a fixed secret-free ``BridgeError``. Predictions stay
  labelled early estimates and are never presented as calibrated accuracy.
- The bridge calls only public ``PilotWorkflowStore`` methods
  (``open_case``, ``record_brief``, ``list_approvals``,
  ``request_approval``, ``get_case``). It opens/reuses one case per tenant and
  closure phase using the store's active signal-fingerprint dedupe, records a
  deterministic brief carrying the prediction's honest labels, and requests
  one pending approval on the requested gate (default ``dispatch``). It never
  approves, rejects, decides, auto-approves or executes spend/dispatch; human
  approval gates remain intact and an operator/human must decide later.
- Idempotency: re-running the same tenant + closure + prediction + gate
  request while the case is active returns the same case and same pending
  approval without adding duplicate cases, approvals or timeline entries. A
  changed prediction or approval request updates the brief in place (the
  workflow engine voids the prior pending approval as a material change) and
  requests fresh pending approval; still no duplicate case. If the case has
  already reached a terminal status, the existing workflow semantics apply:
  ``open_case`` dedupes only active fingerprints, so a later run opens a new
  case with the same fingerprint.
- Reopened closures: a record with ``status='reopened'`` gets a distinct
  deterministic fingerprint phase (``closure:<id>:reopened`` versus
  ``closure:<id>:open``). Existing workflow semantics have no reopen-terminal
  method, so the bridge **creates a NEW workflow case** for the reopened
  closure rather than reopening a prior case; re-running that same reopened
  record is idempotent on the new active case. The earlier case is left
  untouched (no implicit close/resolve and no approval changes).

Synthetic/local use only. **NOT YET READY FOR PILOTS.** No invented prices,
customers or accuracy claims are produced: the brief's single placeholder
move has no cost, and amounts are only passed through when a caller explicitly
supplies one for a spend approval request.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
import hashlib
import math
import re

from . import closure_ml
from . import pilot_workflow as workflow

__all__ = [
    'BridgeError', 'ClosureWorkflowBridge', 'PilotClosureWorkflowBridge',
    'sync_closure_case', 'REOPENED_CLOSURE_POLICY',
]

REOPENED_CLOSURE_POLICY = (
    'reopened closure creates a new workflow case with reopened fingerprint '
    'phase; prior case is left untouched; re-run is idempotent while active'
)

_SUPPORTED_CLOSURE_STATUSES = ('open', 'reopened')
_CLOSURE_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$')
_TENANT_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}$')
_USER_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:@-]{0,253}$')
_CURRENCY_RE = re.compile(r'^[A-Z]{3}$')
_SECRET_LIKE = re.compile(
    r'(?i)(?:\b(?:password|passwd|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|private[_-]?key|session|csrf|otp|bearer|'
    r'signature)\s*[:=]|^\s*bearer\s+\S+'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)')
_PENDING_APPROVAL_ACTION = 'request_human_approval'
_REQUIRED_STORE_METHODS = (
    'open_case', 'record_brief', 'list_approvals', 'request_approval',
    'get_case',
)
_OPTIONAL_PREDICTION_NUMBER_KEYS = (
    'p50_remaining_days', 'p80_remaining_days', 'elapsed_days',
    'runway_hours', 'breach_probability',
)


class BridgeError(ValueError):
    """Fixed, secret-free bridge error (never interpolates raw input)."""

    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(message)


def _error(code, message):
    raise BridgeError(code, message)


def _translate_workflow_error(exc):
    if isinstance(exc, workflow.WorkflowSecretError):
        return BridgeError(
            'secret_rejected', 'Workflow rejected secret-like content.')
    if isinstance(exc, workflow.WorkflowStaleError):
        return BridgeError(
            'stale_data', 'Workflow data is stale for this action.')
    if isinstance(exc, workflow.WorkflowLimitError):
        return BridgeError(
            'limit_exceeded', 'Workflow limit or approver routing blocked '
            'this request.')
    if isinstance(exc, workflow.WorkflowForbiddenError):
        return BridgeError(
            'forbidden', 'Workflow action is forbidden.')
    if isinstance(exc, workflow.WorkflowNotFoundError):
        return BridgeError(
            'not_found', 'Workflow record was not found.')
    if isinstance(exc, workflow.WorkflowConflictError):
        return BridgeError(
            'conflict', 'Workflow record conflicts with existing state.')
    if isinstance(exc, workflow.WorkflowStateError):
        return BridgeError(
            'state_blocked', 'Workflow state blocks this action.')
    if isinstance(exc, workflow.WorkflowStorageError):
        return BridgeError(
            'storage_unavailable', 'Workflow storage is unavailable.')
    if isinstance(exc, workflow.WorkflowValidationError):
        return BridgeError(
            'validation_error', 'Workflow input is invalid.')
    return BridgeError('engine_error', 'Workflow operation failed.')


def _clean_label_value(value, code, message):
    if not isinstance(value, str):
        _error(code, message)
    cleaned = value.strip()
    if (not cleaned or len(cleaned) > 160
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned)):
        _error(code, message)
    return cleaned


def _optional_label_value(value, code, message):
    if value is None:
        return None
    if not isinstance(value, str):
        _error(code, message)
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > 160 or any(ord(ch) < 32 or ord(ch) == 127
                                 for ch in cleaned):
        _error(code, message)
    return cleaned


def _optional_timestamp(value):
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        _error('invalid_closure', 'Closure timestamps are invalid.')
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        _error('invalid_closure', 'Closure timestamps are invalid.')
    if parsed.tzinfo is None:
        _error('invalid_closure', 'Closure timestamps are invalid.')
    return value


def _finite_number(value, *, positive=False, minimum=0.0, maximum=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number):
        return None
    if positive and number <= 0:
        return None
    if number < minimum:
        return None
    if maximum is not None and number > maximum:
        return None
    return number


def _closure_identity(closure):
    if not isinstance(closure, Mapping):
        _error('invalid_closure',
               'Closure record must be a mapping with an open status.')
    status = closure.get('status')
    if status not in _SUPPORTED_CLOSURE_STATUSES:
        _error('invalid_closure',
               'Closure record must have open or reopened status.')
    raw_id = closure.get('closure_id')
    if raw_id is None:
        raw_id = closure.get('id')
    if isinstance(raw_id, bool) or raw_id is None:
        _error('invalid_closure', 'Closure id is invalid.')
    if isinstance(raw_id, int):
        if raw_id <= 0:
            _error('invalid_closure', 'Closure id is invalid.')
        closure_id = str(raw_id)
    elif isinstance(raw_id, str) and _CLOSURE_ID_RE.match(raw_id):
        closure_id = raw_id
    else:
        _error('invalid_closure', 'Closure id is invalid.')
    return closure_id, status


def _prediction_payload(prediction):
    if not isinstance(prediction, Mapping):
        _error('invalid_prediction',
               'Prediction must be a mapping from closure_ml.')
    if (prediction.get('label') != closure_ml.EARLY_ESTIMATE_LABEL
            or prediction.get('calibrated') is not False):
        _error('invalid_prediction',
               'Prediction must carry early_estimate_not_calibrated '
               'labelling with calibrated false.')
    cause_group = prediction.get('cause_group')
    if cause_group not in closure_ml.GROUPS:
        _error('invalid_prediction', 'Prediction cause group is invalid.')
    sample_size = prediction.get('sample_size')
    if (isinstance(sample_size, bool) or not isinstance(sample_size, int)
            or not 0 <= sample_size <= 10**9):
        _error('invalid_prediction', 'Prediction sample size is invalid.')
    p50 = _finite_number(prediction.get('p50_total_days'), positive=True)
    p80 = _finite_number(prediction.get('p80_total_days'), positive=True)
    if p50 is None or p80 is None or p80 < p50:
        _error('invalid_prediction', 'Prediction duration range is invalid.')
    payload = {
        'cause_group': cause_group,
        'sample_size': sample_size,
        'label': closure_ml.EARLY_ESTIMATE_LABEL,
        'calibrated': False,
        'p50_total_days': p50,
        'p80_total_days': p80,
    }
    for key in _OPTIONAL_PREDICTION_NUMBER_KEYS:
        if key not in prediction or prediction.get(key) is None:
            continue
        if key == 'breach_probability':
            number = _finite_number(prediction.get(key), maximum=1.0)
        else:
            number = _finite_number(prediction.get(key))
        if number is None:
            _error('invalid_prediction',
                   'Prediction optional duration fields are invalid.')
        payload[key] = number
    if ('p50_remaining_days' in payload
            and 'p80_remaining_days' in payload
            and payload['p80_remaining_days'] < payload['p50_remaining_days']):
        _error('invalid_prediction', 'Prediction duration range is invalid.')
    return payload


def _approval_request_values(gate, amount_cents, currency):
    if gate not in workflow.GATES:
        _error('invalid_request', 'Approval gate is invalid.')
    if gate == 'spend':
        if amount_cents is None:
            _error('invalid_request',
                   'Spend approval requires an explicit amount_cents.')
        if (isinstance(amount_cents, bool)
                or not isinstance(amount_cents, int)
                or not 1 <= amount_cents <= 10**12):
            _error('invalid_request', 'Spend amount_cents is invalid.')
    elif amount_cents is not None:
        if (isinstance(amount_cents, bool)
                or not isinstance(amount_cents, int)
                or not 1 <= amount_cents <= 10**12):
            _error('invalid_request', 'Approval amount_cents is invalid.')
    if not isinstance(currency, str) or not _CURRENCY_RE.match(currency):
        _error('invalid_request', 'Approval currency is invalid.')
    return amount_cents, currency


def _short_label(text, limit=160):
    return text if len(text) <= limit else text[:limit].rstrip()


class ClosureWorkflowBridge:
    """Tenant-scoped closure -> pilot workflow case bridge (public API only)."""

    def __init__(self, workflow_store):
        if workflow_store is None or any(
                not callable(getattr(workflow_store, name, None))
                for name in _REQUIRED_STORE_METHODS):
            _error('invalid_store',
                   'A PilotWorkflowStore instance is required.')
        self._store = workflow_store

    def sync_case(self, tenant_id, closure, prediction, *, actor,
                  requested_by=None, gate='dispatch', amount_cents=None,
                  currency='AUD', approver_user_id=None, severity='medium',
                  at=None):
        """Create/update one tenant workflow case for a closure + prediction.

        Returns a JSON-safe dict with the public case, pending approval,
        honest prediction labels and explicit no-auto-approval/no-external
        flags. Raises fixed secret-free ``BridgeError`` on invalid input or
        translated workflow failures.
        """
        closure_id, status = _closure_identity(closure)
        phase = 'reopened' if status == 'reopened' else 'open'

        road = _clean_label_value(
            closure.get('road'), 'invalid_closure',
            'Closure record must include road and segment labels.')
        segment = _clean_label_value(
            closure.get('segment'), 'invalid_closure',
            'Closure record must include road and segment labels.')
        cause = _optional_label_value(
            closure.get('cause'), 'invalid_closure',
            'Closure record labels are invalid.')
        restriction_type = _optional_label_value(
            closure.get('restriction_type'), 'invalid_closure',
            'Closure record labels are invalid.')
        source = _optional_label_value(
            closure.get('source'), 'invalid_closure',
            'Closure record labels are invalid.')
        for value in (closure_id, road, segment, cause, restriction_type,
                      source):
            if isinstance(value, str) and _SECRET_LIKE.search(value):
                _error('secret_rejected',
                       'Closure text must not contain secrets.')
        signal_observed_at = _optional_timestamp(
            closure.get('first_seen_closed_at'))
        reading_at = _optional_timestamp(closure.get('last_seen_closed_at'))
        first_seen_open_at = _optional_timestamp(
            closure.get('first_seen_open_at'))

        pred = _prediction_payload(prediction)
        gate_amount, gate_currency = _approval_request_values(
            gate, amount_cents, currency)
        if severity not in workflow.SEVERITIES:
            _error('invalid_request', 'Workflow severity is invalid.')
        if not isinstance(tenant_id, str) or not _TENANT_RE.match(tenant_id):
            _error('invalid_request', 'Tenant id is invalid.')
        if not isinstance(actor, str) or not _USER_RE.match(actor):
            _error('invalid_request', 'Actor is invalid.')
        if requested_by is None:
            requested_by = actor
        if not isinstance(requested_by, str) \
                or not _USER_RE.match(requested_by):
            _error('invalid_request', 'Approval requester is invalid.')
        if requested_by == 'system':
            _error('invalid_request',
                   'Approval requester must be a human user.')
        if approver_user_id is not None and (
                not isinstance(approver_user_id, str)
                or not _USER_RE.match(approver_user_id)
                or approver_user_id == 'system'):
            _error('invalid_request', 'Approver user id is invalid.')

        fingerprint = f'closure:{closure_id}:{phase}'
        site_id = 'closure_' + hashlib.sha256(
            closure_id.encode('utf-8')).hexdigest()[:24]
        move_label = _short_label(
            'Closure response held for human approval ('
            f'{road} / {segment})')
        brief = {
            'moves': [{
                'move_id': _PENDING_APPROVAL_ACTION,
                'label': move_label,
                'requires_human_approval': True,
            }],
            'closure_id': closure_id,
            'closure_status': status,
            'closure_phase': phase,
            'road': road,
            'segment': segment,
            'cause': cause,
            'restriction_type': restriction_type,
            'source': source,
            'first_seen_closed_at': signal_observed_at,
            'last_seen_closed_at': reading_at,
            'first_seen_open_at': first_seen_open_at,
            'prediction': pred,
            'cause_group': pred['cause_group'],
            'sample_size': pred['sample_size'],
            'label': closure_ml.EARLY_ESTIMATE_LABEL,
            'calibrated': False,
            'early_estimate': True,
            'accuracy_claimed': False,
            'not_yet_ready_for_pilots': True,
            'human_approval_required': True,
            'auto_approval': False,
            'approval_request': {
                'gate': gate,
                'amount_cents': gate_amount,
                'currency': gate_currency,
            },
        }
        approval_payload = {
            'bridge': 'pilot_closure_workflow_bridge',
            'closure_id': closure_id,
            'closure_phase': phase,
            'cause_group': pred['cause_group'],
            'sample_size': pred['sample_size'],
            'label': closure_ml.EARLY_ESTIMATE_LABEL,
            'calibrated': False,
            'p50_total_days': pred['p50_total_days'],
            'p80_total_days': pred['p80_total_days'],
            'early_estimate': True,
            'not_yet_ready_for_pilots': True,
        }

        decision_ref = f'closure:{closure_id}:{phase}'
        try:
            opened = self._store.open_case(
                tenant_id, site_id=site_id, site_label=segment,
                corridor_label=road, actor=actor, signal_ref=fingerprint,
                signal_fingerprint=fingerprint, severity=severity,
                signal_observed_at=signal_observed_at, reading_at=reading_at,
                at=at)
            case = opened['case']
            created = bool(opened['created'])
            case_id = case['case_id']
            updated = False
            voided_approvals = []
            if case.get('brief') != brief:
                recorded = self._store.record_brief(
                    tenant_id, case_id, brief=brief, actor=actor,
                    decision_ref=decision_ref, at=at)
                case = recorded['case']
                updated = True
                voided_approvals = list(
                    recorded.get('voided_approvals') or [])
            pending = self._store.list_approvals(
                tenant_id, case_id=case_id, status='pending',
                gate=gate)['items']
            if pending:
                approval = pending[0]
                approval_created = False
            else:
                requested = self._store.request_approval(
                    tenant_id, case_id, gate=gate,
                    requested_by=requested_by, amount_cents=gate_amount,
                    currency=gate_currency, payload=approval_payload,
                    approver_user_id=approver_user_id, at=at)
                approval = requested['approval']
                approval_created = True
            final_case = self._store.get_case(tenant_id, case_id)
            if final_case is None:
                _error('not_found', 'Workflow case was not found.')
        except BridgeError:
            raise
        except workflow.WorkflowError as exc:
            raise _translate_workflow_error(exc) from None

        return {
            'status': 'ok',
            'tenant_id': tenant_id,
            'closure_id': closure_id,
            'closure_status': status,
            'closure_phase': phase,
            'case_id': case_id,
            'case': final_case,
            'created': created,
            'updated': updated,
            'voided_approvals': voided_approvals,
            'approval_id': approval['approval_id'],
            'approval': approval,
            'approval_created': approval_created,
            'approval_gate': approval['gate'],
            'label': closure_ml.EARLY_ESTIMATE_LABEL,
            'calibrated': False,
            'sample_size': pred['sample_size'],
            'cause_group': pred['cause_group'],
            'human_approval_required': True,
            'auto_approval': False,
            'external_calls': 0,
            'not_yet_ready_for_pilots': True,
            'reopened_closure_policy': REOPENED_CLOSURE_POLICY,
        }


PilotClosureWorkflowBridge = ClosureWorkflowBridge


def sync_closure_case(workflow_store, tenant_id, closure, prediction, **kwargs):
    """Convenience wrapper around ``ClosureWorkflowBridge.sync_case``."""
    return ClosureWorkflowBridge(workflow_store).sync_case(
        tenant_id, closure, prediction, **kwargs)

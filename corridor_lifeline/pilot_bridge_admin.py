"""A632 pilot bridge operator CLI wiring (stdlib argparse only).

Operator-facing CLI over the existing public APIs of
``corridor_lifeline.closure_ml``, ``corridor_lifeline.pilot_workflow`` and
``corridor_lifeline.pilot_closure_workflow_bridge``. None of those modules
and no server/frontend file is edited.

Commands (one JSON object on stdout; fixed secret-free JSON error on stderr):
  sync   Given a local closure snapshot JSON file, closure id, tenant/user
         and workflow + closure SQLite paths:
         1. ingest the snapshot into the local closure store via public
            ``ClosureLogger.ingest_snapshot`` (no polling/network),
         2. select the closure record and predict its duration via public
            ``ClosureDurationPredictor.predict`` carrying ``sample_size`` and
            the ``early_estimate_not_calibrated`` label/``calibrated: false``,
         3. open/reuse the tenant workflow case through the A630
            ``ClosureWorkflowBridge`` public method so it lands with a pending
            human approval (default gate dispatch), and
         4. print case id, case/approval state and prediction labels.

  status Read-only (public ``PilotWorkflowStore.list_cases`` /
         ``list_approvals`` only) view of the workflow case and approval
         state for a closure id and tenant. No writes, no approvals, no
         closure-store mutation.

Human approval stays human: this CLI has no approve/reject/decide, dispatch,
spend, send or email path and calls none of those engine methods. No live
polling, scheduler, network, provider or external call exists here.
**NOT YET READY FOR PILOTS.** Synthetic/local use only.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import sqlite3
import sys

from . import closure_ml
from . import pilot_closure_workflow_bridge as bridge
from . import pilot_workflow as workflow

__all__ = ['main', 'build_parser']

_CLOSURE_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$')
_SECRET_LIKE = re.compile(
    r'(?i)(?:\b(?:password|passwd|secret|token|cookie|authorization|'
    r'credential|api[_-]?key|private[_-]?key|session|csrf|otp|bearer|'
    r'signature)\s*[:=]|^\s*bearer\s+\S+'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----'
    r'|\b(?:sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-)[A-Za-z0-9._~+/=-]{4,}'
    r'|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)')
_COMMAND_ALIASES = {
    'sync': 'sync',
    'run': 'sync',
    'bridge': 'sync',
    'sync-case': 'sync',
    'case': 'sync',
    'status': 'status',
    'show': 'status',
    'state': 'status',
}
_TENANT_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}$')


class _DryRunReached(Exception):
    """Sentinel: bridge validation passed and reached the first store call."""


class _ValidationProbe:
    """Store-shaped validation target for the A630 bridge dry run.

    The bridge validates closure, prediction and request arguments before its
    first public store call (open_case), so a dry run rejects bad input with
    the bridge's own fixed errors without touching either SQLite store.
    """

    @staticmethod
    def open_case(*_args, **_kwargs):
        raise _DryRunReached()

    @staticmethod
    def record_brief(*_args, **_kwargs):
        raise _DryRunReached()

    @staticmethod
    def list_approvals(*_args, **_kwargs):
        raise _DryRunReached()

    @staticmethod
    def request_approval(*_args, **_kwargs):
        raise _DryRunReached()

    @staticmethod
    def get_case(*_args, **_kwargs):
        raise _DryRunReached()


class CliError(Exception):
    """Fixed secret-free CLI error (never interpolates raw input)."""

    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(message)


class _Parser(argparse.ArgumentParser):
    """ArgumentParser that never prints usage or raw parse errors."""

    def error(self, message):
        raise CliError('invalid_arguments', 'Invalid arguments')


def _write_json(stream, payload):
    rendered = json.dumps(
        payload, sort_keys=True, allow_nan=False, ensure_ascii=True)
    stream.write(rendered + '\n')


def _fail(code, message):
    raise CliError(code, message)


def _translate_workflow_error(exc):
    if isinstance(exc, workflow.WorkflowSecretError):
        return CliError(
            'secret_rejected', 'Workflow rejected secret-like content.')
    if isinstance(exc, workflow.WorkflowStaleError):
        return CliError(
            'stale_data', 'Workflow data is stale for this action.')
    if isinstance(exc, workflow.WorkflowLimitError):
        return CliError(
            'limit_exceeded',
            'Workflow limit or approver routing blocked this request.')
    if isinstance(exc, workflow.WorkflowForbiddenError):
        return CliError('forbidden', 'Workflow action is forbidden.')
    if isinstance(exc, workflow.WorkflowNotFoundError):
        return CliError('not_found', 'Workflow record was not found.')
    if isinstance(exc, workflow.WorkflowConflictError):
        return CliError(
            'conflict', 'Workflow record conflicts with existing state.')
    if isinstance(exc, workflow.WorkflowStateError):
        return CliError('state_blocked', 'Workflow state blocks this action.')
    if isinstance(exc, workflow.WorkflowStorageError):
        return CliError(
            'storage_unavailable', 'Workflow storage is unavailable.')
    if isinstance(exc, workflow.WorkflowValidationError):
        return CliError('validation_error', 'Workflow input is invalid.')
    return CliError('engine_error', 'Workflow operation failed.')


def _base_ok(command):
    return {
        'ok': True,
        'status': 'ok',
        'command': command,
        'not_yet_ready_for_pilots': True,
        'synthetic_only': True,
        'external_calls': 0,
        'network_used': False,
    }


def _error_payload(command, code, message):
    return {
        'ok': False,
        'command': command,
        'error': {'code': code, 'message': message},
        'not_yet_ready_for_pilots': True,
        'synthetic_only': True,
        'external_calls': 0,
    }


def _require_path(value, label):
    if not isinstance(value, str) or not value.strip():
        _fail('invalid_input', f'{label} path is required.')
    return value


def _load_snapshot(path):
    try:
        with open(path, 'r', encoding='utf-8') as handle:
            data = json.load(handle)
    except FileNotFoundError:
        _fail('snapshot_unavailable', 'Snapshot file is unavailable.')
    except IsADirectoryError:
        _fail('snapshot_unavailable', 'Snapshot file is unavailable.')
    except OSError:
        _fail('snapshot_unavailable', 'Snapshot file is unavailable.')
    except UnicodeDecodeError:
        _fail('snapshot_invalid_utf8',
              'Snapshot file is not valid UTF-8 JSON.')
    except json.JSONDecodeError:
        _fail('snapshot_invalid_json', 'Snapshot file is not valid JSON.')
    metadata = {}
    if isinstance(data, dict):
        metadata = data
        data = data.get('records')
    if not isinstance(data, list) or any(
            not isinstance(record, dict) for record in data):
        _fail('snapshot_invalid_shape',
              'Snapshot must be a JSON list of record objects or an object '
              'with a records list.')
    return data, metadata


def _validate_timestamp(value, label):
    if not isinstance(value, str) or not value.strip():
        _fail('invalid_input', f'{label} must be an ISO-8601 timestamp.')
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        _fail('invalid_input', f'{label} must be an ISO-8601 timestamp.')
    if parsed.tzinfo is None:
        _fail('invalid_input',
              f'{label} must include a timezone offset.')
    return value


def _validate_closure_id(value):
    if not isinstance(value, str) or not _CLOSURE_ID_RE.match(value):
        _fail('invalid_closure_id', 'Closure id is invalid.')
    return value


def _safe_source(value):
    if not isinstance(value, str):
        _fail('snapshot_source_invalid', 'Snapshot source is invalid.')
    cleaned = value.strip()
    if (not cleaned or len(cleaned) > 160
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned)
            or _SECRET_LIKE.search(cleaned)):
        _fail('snapshot_source_invalid', 'Snapshot source is invalid.')
    return cleaned


def _validate_tenant(value):
    if not isinstance(value, str) or not _TENANT_RE.match(value):
        _fail('invalid_request', 'Tenant id is invalid.')
    return value


def _prevalidate_sync(tenant_id, closure, prediction, **kwargs):
    """Run the bridge's own input validation without touching SQLite."""
    try:
        bridge.ClosureWorkflowBridge(_ValidationProbe()).sync_case(
            tenant_id, closure, prediction, **kwargs)
    except _DryRunReached:
        return
    except bridge.BridgeError as exc:
        raise CliError(exc.code, exc.message) from None
    except workflow.WorkflowError as exc:
        raise _translate_workflow_error(exc) from None
    _fail('operation_failed', 'Operation failed.')


def _select_closure(records, closure_id):
    for record in records:
        raw_id = record.get('closure_id')
        if raw_id is None:
            raw_id = record.get('id')
        if raw_id is None:
            raw_id = record.get('external_id')
        if raw_id is None or isinstance(raw_id, bool):
            continue
        if str(raw_id) != closure_id:
            continue
        closure = dict(record)
        closure.setdefault('status', 'open')
        if 'closure_id' not in closure and 'id' not in closure:
            closure['closure_id'] = closure_id
        return closure
    # Raw feed snapshots may have no ids at all: allow 1-based selection.
    if records and all(
            record.get('closure_id') is None and record.get('id') is None
            and record.get('external_id') is None for record in records):
        if closure_id.isdigit():
            index = int(closure_id)
            if 1 <= index <= len(records):
                closure = dict(records[index - 1])
                closure.setdefault('status', 'open')
                closure['closure_id'] = closure_id
                return closure
    _fail('closure_not_found', 'Closure id was not found in snapshot.')


def _finite_number(value, label):
    if not math.isfinite(value) or value < 0:
        _fail('invalid_input',
              f'{label} must be a non-negative finite number.')
    return value


def _ingest_closure_snapshot(closure_db, source, observed_at, records):
    try:
        logger = closure_ml.ClosureLogger(closure_db)
    except (OSError, sqlite3.Error, ValueError):
        _fail('closure_db_unavailable', 'Closure database is unavailable.')
    try:
        try:
            result = logger.ingest_snapshot(source, observed_at, records)
        except (ValueError, TypeError, sqlite3.Error):
            _fail('snapshot_ingest_failed',
                  'Snapshot could not be ingested into the closure store.')
        return result
    finally:
        try:
            logger.db.close()
        except sqlite3.Error:
            pass


def _open_workflow_store(workflow_db):
    try:
        return workflow.PilotWorkflowStore(workflow_db)
    except workflow.WorkflowError as exc:
        raise _translate_workflow_error(exc) from None
    except (OSError, sqlite3.Error, ValueError, TypeError):
        _fail('storage_unavailable', 'Workflow storage is unavailable.')


def _close_store(store):
    try:
        store.close()
    except Exception:
        pass


def _predict_for_closure(closure, elapsed_days, runway_hours):
    cause = closure.get('cause_group')
    if cause not in closure_ml.GROUPS:
        cause = closure.get('cause')
    if not isinstance(cause, str) or not cause.strip():
        _fail('prediction_failed', 'Prediction could not be computed.')
    try:
        prediction = closure_ml.ClosureDurationPredictor().predict(
            cause, elapsed_days=elapsed_days, runway_hours=runway_hours)
    except (ValueError, TypeError, OverflowError):
        _fail('prediction_failed', 'Prediction could not be computed.')
    if (prediction.get('label') != closure_ml.EARLY_ESTIMATE_LABEL
            or prediction.get('calibrated') is not False):
        _fail('prediction_failed', 'Prediction labelling is invalid.')
    return prediction


def cmd_sync(args):
    closure_id = _validate_closure_id(args.closure_id)
    _require_path(args.workflow_db, 'Workflow database')
    _require_path(args.closure_db, 'Closure database')
    tenant_id = _validate_tenant(args.tenant)
    if not isinstance(args.user, str) or not args.user.strip():
        _fail('invalid_input', 'User is required.')
    elapsed_days = _finite_number(args.elapsed_days, 'Elapsed days')
    runway_hours = None
    if args.runway_hours is not None:
        runway_hours = _finite_number(args.runway_hours, 'Runway hours')
    at = None
    if args.at is not None:
        at = _validate_timestamp(args.at, 'Workflow time')

    records, metadata = _load_snapshot(args.snapshot)
    source_value = args.source
    if source_value is None:
        source_value = metadata.get('source')
    source = _safe_source(
        'operator_snapshot' if source_value is None else source_value)
    observed_value = args.observed_at
    if observed_value is None:
        observed_value = metadata.get('observed_at')
    if observed_value is None:
        observed_at = datetime.now(timezone.utc).replace(
            microsecond=0).isoformat()
    else:
        observed_at = _validate_timestamp(observed_value, 'Observed time')

    closure = _select_closure(records, closure_id)
    prediction = _predict_for_closure(closure, elapsed_days, runway_hours)
    sync_kwargs = {
        'actor': args.user,
        'requested_by': args.requested_by,
        'gate': args.gate,
        'amount_cents': args.amount_cents,
        'currency': args.currency,
        'approver_user_id': args.approver,
        'severity': args.severity,
        'at': at,
    }
    # Reject invalid closure/prediction/request input with fixed bridge
    # errors before writing either SQLite store.
    _prevalidate_sync(tenant_id, closure, prediction, **sync_kwargs)

    closure_ingest = _ingest_closure_snapshot(
        args.closure_db, source, observed_at, records)

    store = _open_workflow_store(args.workflow_db)
    try:
        bridge_runner = bridge.ClosureWorkflowBridge(store)
        try:
            result = bridge_runner.sync_case(
                tenant_id, closure, prediction, **sync_kwargs)
        except bridge.BridgeError as exc:
            raise CliError(exc.code, exc.message) from None
        except workflow.WorkflowError as exc:
            raise _translate_workflow_error(exc) from None
    finally:
        _close_store(store)

    approval = result['approval']
    case = result['case']
    payload = _base_ok('sync')
    payload.update({
        'tenant_id': args.tenant,
        'closure_id': result['closure_id'],
        'closure_status': result['closure_status'],
        'closure_phase': result['closure_phase'],
        'case_id': result['case_id'],
        'case_status': case['status'],
        'case_state': case['status'],
        'approval_id': result['approval_id'],
        'approval_status': approval['status'],
        'approval_state': approval['status'],
        'approval_gate': result['approval_gate'],
        'approval_created': result['approval_created'],
        'created': result['created'],
        'updated': result['updated'],
        'voided_approvals': result['voided_approvals'],
        'label': prediction['label'],
        'calibrated': prediction['calibrated'],
        'sample_size': prediction['sample_size'],
        'cause_group': prediction['cause_group'],
        'prediction': prediction,
        'case': case,
        'approval': approval,
        'human_approval_required': True,
        'auto_approval': False,
        'closure_ingest': closure_ingest,
        'reopened_closure_policy': result['reopened_closure_policy'],
    })
    return payload


def _list_all_cases(store, tenant_id):
    items = []
    offset = 0
    for _ in range(100):
        page = store.list_cases(tenant_id, limit=500, offset=offset)
        batch = page['items']
        items.extend(batch)
        if len(batch) < 500:
            break
        offset += len(batch)
    return items


def _list_all_approvals(store, tenant_id, case_id):
    items = []
    offset = 0
    for _ in range(100):
        page = store.list_approvals(
            tenant_id, case_id=case_id, limit=500, offset=offset)
        batch = page['items']
        items.extend(batch)
        if len(batch) < 500:
            break
        offset += len(batch)
    return items


def _latest(items, key_fields):
    if not items:
        return None
    return max(items, key=lambda item: tuple(
        str(item.get(field) or '') for field in key_fields))


def cmd_status(args):
    closure_id = _validate_closure_id(args.closure_id)
    workflow_db = _require_path(args.workflow_db, 'Workflow database')
    tenant_id = _validate_tenant(args.tenant)
    phase = args.phase
    if phase is not None and phase not in ('open', 'reopened'):
        _fail('invalid_input', 'Closure phase is invalid.')

    fingerprints = {
        f'closure:{closure_id}:open', f'closure:{closure_id}:reopened'}
    if phase is not None:
        fingerprints = {f'closure:{closure_id}:{phase}'}

    payload = _base_ok('status')
    payload.update({
        'tenant_id': args.tenant,
        'closure_id': closure_id,
        'found': False,
        'case_count': 0,
        'case_id': None,
        'case_status': None,
        'case_state': None,
        'approval_id': None,
        'approval_status': None,
        'approval_state': None,
        'approval_gate': None,
        'approval': None,
        'approvals': [],
        'cases': [],
        'label': None,
        'calibrated': False,
        'sample_size': None,
        'cause_group': None,
        'human_approval_required': True,
        'auto_approval': False,
    })
    if workflow_db != ':memory:' and not Path(workflow_db).exists():
        return payload

    store = _open_workflow_store(workflow_db)
    try:
        try:
            all_cases = _list_all_cases(store, tenant_id)
            matched = [
                case for case in all_cases
                if case.get('signal_fingerprint') in fingerprints
            ]
            summaries = []
            for case in matched:
                approvals = _list_all_approvals(
                    store, tenant_id, case['case_id'])
                latest_approval = _latest(
                    approvals, ('created_at', 'approval_id'))
                brief = case.get('brief') or {}
                pred = brief.get('prediction') or {}
                fingerprint = case.get('signal_fingerprint') or ''
                case_phase = fingerprint.rsplit(':', 1)[-1]
                summary = {
                    'case_id': case['case_id'],
                    'case_status': case['status'],
                    'case_state': case['status'],
                    'opened_at': case.get('opened_at'),
                    'closure_id': closure_id,
                    'closure_phase': case_phase,
                    'approval_id': (latest_approval['approval_id']
                                    if latest_approval else None),
                    'approval_status': (latest_approval['status']
                                        if latest_approval else None),
                    'approval_state': (latest_approval['status']
                                       if latest_approval else None),
                    'approval_gate': (latest_approval['gate']
                                      if latest_approval else None),
                    'approval': latest_approval,
                    'approvals': approvals,
                    'case': case,
                    'label': brief.get('label') or pred.get('label'),
                    'calibrated': bool(brief.get('calibrated', False)),
                    'sample_size': (pred.get('sample_size')
                                    if pred else brief.get('sample_size')),
                    'cause_group': (pred.get('cause_group')
                                    if pred else brief.get('cause_group')),
                    'prediction': pred or None,
                    'human_approval_required': True,
                    'auto_approval': False,
                }
                summaries.append(summary)
        except workflow.WorkflowError as exc:
            raise _translate_workflow_error(exc) from None
    finally:
        _close_store(store)

    if not summaries:
        return payload
    latest = _latest(summaries, ('opened_at', 'case_id'))
    payload.update({
        'found': True,
        'case_count': len(summaries),
        'case_id': latest['case_id'],
        'case_status': latest['case_status'],
        'case_state': latest['case_state'],
        'approval_id': latest['approval_id'],
        'approval_status': latest['approval_status'],
        'approval_state': latest['approval_state'],
        'approval_gate': latest['approval_gate'],
        'approval': latest['approval'],
        'approvals': latest['approvals'],
        'cases': summaries,
        'label': latest['label'],
        'calibrated': latest['calibrated'],
        'sample_size': latest['sample_size'],
        'cause_group': latest['cause_group'],
        'prediction': latest['prediction'],
        'closure_phase': latest['closure_phase'],
        'reopened_closure_policy': bridge.REOPENED_CLOSURE_POLICY,
    })
    return payload


def build_parser():
    parser = _Parser(
        prog='pilot_bridge_admin',
        description='AtlasIQ pilot closure-to-workflow bridge operator CLI '
                    '(local SQLite/JSON; pending human approval only).')
    subparsers = parser.add_subparsers(
        dest='command', required=True, parser_class=_Parser)

    sync = subparsers.add_parser(
        'sync', aliases=['run', 'bridge', 'sync-case', 'case'],
        help='Predict closure duration and sync a tenant workflow case.')
    sync.add_argument(
        '--snapshot', required=True, help='Local closure snapshot JSON file.')
    sync.add_argument(
        '--closure-id', dest='closure_id', required=True,
        help='Closure id inside the snapshot.')
    sync.add_argument(
        '--tenant', '--tenant-id', dest='tenant', required=True,
        help='Tenant id scoping the workflow case.')
    sync.add_argument(
        '--user', '--actor', dest='user', required=True,
        help='Human operator user id.')
    sync.add_argument(
        '--workflow-db', '--workflow-store', dest='workflow_db',
        required=True, help='Private workflow SQLite path.')
    sync.add_argument(
        '--closure-db', '--closure-store', dest='closure_db', required=True,
        help='Local closure SQLite path (snapshot ingested via ClosureLogger).')
    sync.add_argument(
        '--requested-by', dest='requested_by', default=None,
        help='Human approval requester (defaults to --user).')
    sync.add_argument('--gate', default='dispatch', help='Approval gate.')
    sync.add_argument(
        '--amount-cents', dest='amount_cents', type=int, default=None,
        help='Explicit integer amount for a spend approval request.')
    sync.add_argument('--currency', default='AUD', help='Currency code.')
    sync.add_argument(
        '--approver', dest='approver', default=None,
        help='Optional explicit assigned approver user id.')
    sync.add_argument(
        '--severity', default='medium', help='Workflow severity.')
    sync.add_argument(
        '--source', default=None,
        help='Snapshot source label (defaults to snapshot metadata).')
    sync.add_argument(
        '--observed-at', dest='observed_at', default=None,
        help='ISO-8601 timezone-aware snapshot observation time.')
    sync.add_argument(
        '--elapsed-days', dest='elapsed_days', type=float, default=0.0,
        help='Elapsed closure days for prediction (>= 0).')
    sync.add_argument(
        '--runway-hours', dest='runway_hours', type=float, default=None,
        help='Optional runway hours for prediction (>= 0).')
    sync.add_argument(
        '--at', default=None,
        help='Optional ISO-8601 timezone-aware workflow action time.')
    sync.set_defaults(handler=cmd_sync)

    status = subparsers.add_parser(
        'status', aliases=['show', 'state'],
        help='Read-only case/approval status for a closure id.')
    status.add_argument(
        '--closure-id', dest='closure_id', required=True,
        help='Closure id inside the snapshot.')
    status.add_argument(
        '--tenant', '--tenant-id', dest='tenant', required=True,
        help='Tenant id scoping the read.')
    status.add_argument(
        '--workflow-db', '--workflow-store', dest='workflow_db',
        required=True, help='Private workflow SQLite path.')
    status.add_argument(
        '--closure-db', '--closure-store', dest='closure_db', default=None,
        help='Optional closure SQLite path (accepted, never touched).')
    status.add_argument(
        '--phase', default=None, choices=['open', 'reopened'],
        help='Optional closure phase filter.')
    status.set_defaults(handler=cmd_status)
    return parser


def main(argv=None, *, stdout=None, stderr=None):
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr
    command = None
    try:
        args = build_parser().parse_args(argv)
        command = _COMMAND_ALIASES.get(args.command, args.command)
        payload = args.handler(args)
        _write_json(out, payload)
        return 0
    except CliError as exc:
        try:
            _write_json(err, _error_payload(command, exc.code, exc.message))
        except Exception:
            pass
        return 2
    except bridge.BridgeError as exc:
        try:
            _write_json(err, _error_payload(command, exc.code, exc.message))
        except Exception:
            pass
        return 2
    except workflow.WorkflowError as exc:
        mapped = _translate_workflow_error(exc)
        try:
            _write_json(err, _error_payload(
                command, mapped.code, mapped.message))
        except Exception:
            pass
        return 2
    except (OSError, ValueError, TypeError, OverflowError,
            sqlite3.Error, UnicodeError):
        try:
            _write_json(err, _error_payload(
                command, 'operation_failed', 'Operation failed.'))
        except Exception:
            pass
        return 1
    except Exception:
        try:
            _write_json(err, _error_payload(
                command, 'operation_failed', 'Operation failed.'))
        except Exception:
            pass
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

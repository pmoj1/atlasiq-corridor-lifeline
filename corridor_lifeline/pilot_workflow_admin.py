"""A628 pilot workflow operator CLI wiring (stdlib argparse only).

Backend-only operator surface over the existing W0-W5 workflow modules. It
does not reimplement or bypass any engine rule: every command calls the
public API of ``pilot_workflow.PilotWorkflowStore``,
``pilot_workflow_pack.PilotWorkflowPackStore`` or
``pilot_workflow_chaser.PilotWorkflowChaserService`` on a private SQLite path
and returns JSON. No existing module, server, OpenAPI, frontend or sibling
file is edited.

Commands (``--db`` and ``--tenant`` are required on every command):
  list-cases (alias list)       List tenant cases (--status/--site-id/page)
  show-timeline (alias show)    Show one tenant case timeline (--case-id)
  list-pending-approvals        List pending approvals (aliases list-approvals,
                                pending-approvals)
  list-packs                    List tenant permit packs (read-only)
  approve                       Approve one pending approval via engine
                                (--approval-id, explicit approver required)
  reject                        Reject one pending approval via engine
                                (--approval-id, explicit approver, --reason)
  snooze                        Snooze one pending approval via engine
                                (--approval-id, explicit approver required)
  list-outbox                   Dry-run listing of tenant fake chaser outbox
                                (--actor with can_view required; sends nothing)

Safety contract:
- ``approver_user_id`` is an explicit required argument on approve/reject/
  snooze; there is no default, no implicit operator/system identity and no
  auto-approval path. All engine checks (pending status, assigned approver,
  per-gate grant, limit, separation of duties, legality gate, payload binding,
  staleness, expiry, snooze bound) re-run inside the engine.
- ``list-outbox`` is read-only through ``list_outbox`` only; it never calls
  ``dispatch_fake_outbox``, ``run_timer_sweep``, ``enqueue_draft``,
  ``auto_enqueue_draft`` or any sending/network/email function. The outbox is
  the existing fake provider (``provider='fake'``, ``external_calls=0``).
- Success and error output is one line of JSON. Errors carry a fixed
  secret-free code/message (no raw arguments, SQLite path, secret, stack or
  traceback); argparse errors are converted to the same JSON shape.
- Synthetic/local use only; no network, email, SMS, spending, deployment,
  provider/LLM call or scheduler exists here. **NOT YET READY FOR PILOTS**.
"""
from __future__ import annotations

import argparse
import json
import sys

from . import pilot_workflow as workflow
from . import pilot_workflow_chaser as chaser
from . import pilot_workflow_pack as pack

_CANONICAL_COMMANDS = {
    'list': 'list-cases',
    'show': 'show-timeline',
    'list-approvals': 'list-pending-approvals',
    'pending-approvals': 'list-pending-approvals',
    'approvals': 'list-pending-approvals',
    'list-chaser-outbox': 'list-outbox',
    'outbox': 'list-outbox',
    'chaser-outbox': 'list-outbox',
}


class _ArgumentError(Exception):
    """Internal signal for a fixed JSON argument error."""


class _JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message):  # noqa: D401 - argparse hook
        raise _ArgumentError()


def _json_line(stream, payload):
    stream.write(json.dumps(payload, sort_keys=True) + '\n')


def _base_payload(ok, command):
    return {
        'ok': ok,
        'command': command,
        'not_yet_ready_for_pilots': True,
        'synthetic_only': True,
    }


def _success_payload(command, tenant, result, *, dry_run=False):
    payload = _base_payload(True, command)
    payload.update({
        'tenant_id': tenant,
        'external_calls': 0,
        'network_used': False,
        'sending_performed': False,
        'result': result,
    })
    if dry_run:
        payload['dry_run'] = True
    return payload


def _error_payload(command, code, message):
    payload = _base_payload(False, command)
    payload['error'] = {'code': code, 'message': message}
    return payload


def _classify_engine_error(exc):
    """Map an existing workflow-module error to a fixed CLI code/message."""
    if isinstance(exc, (
            workflow.WorkflowSecretError,
            chaser.WorkflowChaserSecretError)):
        return 'secret_rejected', str(exc) or 'secret-like content rejected'
    if isinstance(exc, (
            workflow.WorkflowNotFoundError,
            pack.WorkflowPackNotFoundError,
            chaser.WorkflowChaserNotFoundError)):
        return 'not_found', str(exc) or 'workflow record not found'
    if isinstance(exc, workflow.WorkflowStaleError):
        return 'stale_data', str(exc) or 'stale data blocks this action'
    if isinstance(exc, (
            workflow.WorkflowLimitError,
            pack.WorkflowPackLimitError,
            chaser.WorkflowChaserRateLimitError)):
        return 'limit_exceeded', str(exc) or 'workflow limit exceeded'
    if isinstance(exc, (
            workflow.WorkflowForbiddenError,
            chaser.WorkflowChaserPermissionError)):
        return 'forbidden', str(exc) or 'operator action is forbidden'
    if isinstance(exc, (
            workflow.WorkflowConflictError,
            pack.WorkflowPackConflictError,
            chaser.WorkflowChaserConflictError)):
        return 'conflict', str(exc) or 'workflow record conflict'
    if isinstance(exc, (
            workflow.WorkflowStateError,
            pack.WorkflowPackStateError,
            chaser.WorkflowChaserStateError,
            chaser.WorkflowChaserTokenError)):
        return 'state_blocked', str(exc) or 'workflow state blocks this action'
    if isinstance(exc, workflow.WorkflowStorageError):
        return 'storage_unavailable', 'workflow storage is unavailable'
    if isinstance(exc, pack.WorkflowPackStorageError):
        return 'storage_unavailable', 'workflow pack storage is unavailable'
    if isinstance(exc, chaser.WorkflowChaserStorageError):
        return 'storage_unavailable', 'workflow chaser storage is unavailable'
    if isinstance(exc, (
            workflow.WorkflowValidationError,
            pack.WorkflowPackValidationError,
            chaser.WorkflowChaserValidationError)):
        return 'validation_error', str(exc) or 'workflow request is invalid'
    if isinstance(exc, (
            workflow.WorkflowError,
            pack.WorkflowPackError,
            chaser.WorkflowChaserError)):
        return 'engine_error', str(exc) or 'workflow engine error'
    return 'internal_error', 'operator command failed'


def _add_common(parser):
    parser.add_argument(
        '--db', dest='db_path', required=True,
        help='private workflow SQLite database path')
    parser.add_argument(
        '--tenant', '--tenant-id', '--tenant_id', dest='tenant',
        required=True, help='tenant id scoping every command')


def _add_paging(parser):
    parser.add_argument('--limit', type=int, default=None)
    parser.add_argument('--offset', type=int, default=None)


def _page_kwargs(args):
    kwargs = {}
    if args.limit is not None:
        kwargs['limit'] = args.limit
    if args.offset is not None:
        kwargs['offset'] = args.offset
    return kwargs


def _build_parser():
    parser = _JsonArgumentParser(
        prog='pilot_workflow_admin',
        description='AtlasIQ pilot workflow operator CLI (synthetic/local only)')
    commands = parser.add_subparsers(
        dest='command', required=True, parser_class=_JsonArgumentParser)

    cases = commands.add_parser(
        'list-cases', aliases=['list'], help='List tenant workflow cases')
    _add_common(cases)
    cases.add_argument('--status', default=None)
    cases.add_argument('--site-id', dest='site_id', default=None)
    _add_paging(cases)

    timeline = commands.add_parser(
        'show-timeline', aliases=['show'], help='Show a case timeline')
    _add_common(timeline)
    timeline.add_argument('--case-id', dest='case_id', required=True)
    timeline.add_argument('--kind', default=None)
    _add_paging(timeline)

    approvals = commands.add_parser(
        'list-pending-approvals',
        aliases=['list-approvals', 'pending-approvals', 'approvals'],
        help='List pending tenant workflow approvals')
    _add_common(approvals)
    approvals.add_argument('--case-id', dest='case_id', default=None)
    approvals.add_argument('--gate', default=None)
    approvals.add_argument(
        '--awaiting-user', '--awaiting-user-id', dest='awaiting_user',
        default=None)
    _add_paging(approvals)

    packs = commands.add_parser(
        'list-packs', help='List tenant permit packs')
    _add_common(packs)
    packs.add_argument('--status', default=None)
    packs.add_argument('--case-id', dest='case_id', default=None)
    _add_paging(packs)

    approve = commands.add_parser(
        'approve', help='Approve a pending approval through the engine')
    _add_common(approve)
    approve.add_argument('--approval-id', dest='approval_id', required=True)
    approve.add_argument(
        '--approver', '--approver-id', '--approver-user-id',
        dest='approver_user_id', required=True)
    approve.add_argument('--reason', default=None)
    approve.add_argument(
        '--stale-override-reason', dest='stale_override_reason',
        default=None)

    reject = commands.add_parser(
        'reject', help='Reject a pending approval through the engine')
    _add_common(reject)
    reject.add_argument('--approval-id', dest='approval_id', required=True)
    reject.add_argument(
        '--approver', '--approver-id', '--approver-user-id',
        dest='approver_user_id', required=True)
    reject.add_argument('--reason', required=True)

    snooze = commands.add_parser(
        'snooze', help='Snooze a pending approval through the engine')
    _add_common(snooze)
    snooze.add_argument('--approval-id', dest='approval_id', required=True)
    snooze.add_argument(
        '--approver', '--approver-id', '--approver-user-id',
        dest='approver_user_id', required=True)

    outbox = commands.add_parser(
        'list-outbox',
        aliases=['list-chaser-outbox', 'outbox', 'chaser-outbox'],
        help='Dry-run PDF listing of the fake chaser outbox (sends nothing)')
    _add_common(outbox)
    outbox.add_argument(
        '--actor', '--user-id', dest='actor', required=True)
    outbox.add_argument('--status', default=None)
    _add_paging(outbox)
    return parser


def _run_command(args, command):
    tenant = args.tenant
    db_path = args.db_path
    if command == 'list-cases':
        with workflow.PilotWorkflowStore(db_path) as store:
            return store.list_cases(
                tenant, status=args.status, site_id=args.site_id,
                **_page_kwargs(args))
    if command == 'show-timeline':
        with workflow.PilotWorkflowStore(db_path) as store:
            return store.list_timeline(
                tenant, args.case_id, kind=args.kind,
                **_page_kwargs(args))
    if command == 'list-pending-approvals':
        with workflow.PilotWorkflowStore(db_path) as store:
            return store.list_approvals(
                tenant, case_id=args.case_id, status='pending',
                gate=args.gate, awaiting_user=args.awaiting_user,
                **_page_kwargs(args))
    if command == 'list-packs':
        with pack.PilotWorkflowPackStore(db_path) as store:
            return store.list_permit_packs(
                tenant, status=args.status, case_id=args.case_id,
                **_page_kwargs(args))
    if command == 'approve':
        with workflow.PilotWorkflowStore(db_path) as store:
            return store.approve(
                tenant, args.approval_id, actor=args.approver_user_id,
                reason=args.reason,
                stale_override_reason=args.stale_override_reason)
    if command == 'reject':
        with workflow.PilotWorkflowStore(db_path) as store:
            return store.reject(
                tenant, args.approval_id, actor=args.approver_user_id,
                reason=args.reason)
    if command == 'snooze':
        with workflow.PilotWorkflowStore(db_path) as store:
            return store.snooze_approval(
                tenant, args.approval_id, actor=args.approver_user_id)
    if command == 'list-outbox':
        with chaser.PilotWorkflowChaserService(db_path) as service:
            return service.list_outbox(
                tenant, args.actor, status=args.status,
                **_page_kwargs(args))
    raise _ArgumentError()


def main(argv=None, *, stdout=None, stderr=None):
    """Run one operator command; return exit status 0 (ok) or 2 (error)."""
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except _ArgumentError:
        _json_line(err, _error_payload(
            None, 'invalid_arguments', 'invalid command arguments'))
        return 2
    command = _CANONICAL_COMMANDS.get(args.command, args.command)
    try:
        result = _run_command(args, command)
    except Exception as exc:  # Engine/storage failures become fixed JSON.
        if isinstance(exc, _ArgumentError):
            code, message = 'invalid_arguments', 'invalid command arguments'
        else:
            code, message = _classify_engine_error(exc)
        _json_line(err, _error_payload(command, code, message))
        return 2
    _json_line(out, _success_payload(
        command, args.tenant, result, dry_run=(command == 'list-outbox')))
    return 0


if __name__ == '__main__':
    sys.exit(main())

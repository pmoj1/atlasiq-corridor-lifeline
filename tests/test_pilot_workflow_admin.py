"""Synthetic tests for the A628/A634 pilot workflow operator CLI.

Private temp SQLite only; injected synthetic labels; no real customer,
supplier, authority, permit, fee or customer data and no network, email,
sending, dispatch, spending or scheduler. Proves tenant isolation, explicit
approver requirement, engine-owned decision/gate enforcement (approve, reject,
bounded snooze), fixed secret-free JSON errors, read-only pack listing and a
dry-run chaser outbox listing that sends nothing. A634 adds coverage for the
open-case, request-approval and grant-approver commands: tenant-scoped cases,
pending gate requests, explicit human grants, ungranted-approver rejection,
end-to-end grant/request/approve, and fixed errors without DB mutation.
"""
from datetime import datetime, timedelta, timezone
import ast
import io
import json
import os
from pathlib import Path
import tempfile
import unittest

from corridor_lifeline import pilot_workflow_admin as admin
from corridor_lifeline import pilot_workflow as wf
from corridor_lifeline import pilot_workflow_chaser as chaser
from corridor_lifeline import pilot_workflow_pack as wp

TENANT = 'ten_admin_alpha'
OTHER = 'ten_admin_bravo'
SECRET_MARKER = 'SYNTHETIC-A628-SECRET-MARKER-9c4e'
BRIEF = {
    'moves': [
        {'move_id': 'alt_route', 'label': 'Alternate route top-up',
         'cost_cents': 900_000, 'cost_basis': 'modelled',
         'lead_minutes': 360, 'permit_required': True},
        {'move_id': 'monitor', 'label': 'Do nothing and monitor',
         'cost_cents': 0, 'cost_basis': 'modelled'},
    ],
    'runway_hours': 31.5, 'closure_p50_hours': 18, 'closure_p80_hours': 40,
    'calibrated_probability': False, 'accuracy_claimed': False,
    'savings_basis': 'modelled',
}
FORBIDDEN_CALLS = {
    'dispatch_fake_outbox', 'run_timer_sweep', 'auto_enqueue_draft',
    'enqueue_draft', 'set_sending_enabled', 'evaluate_timers',
    'create_draft', 'approve_draft', 'reject_draft', 'send',
}


class WorkflowAdminCliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_path = os.path.join(self._tmp.name, 'synthetic-workflow.sqlite')
        self._fingerprint = 0
        self._base = (datetime.now(timezone.utc).replace(microsecond=0)
                      - timedelta(minutes=3))

    # -- helpers ------------------------------------------------------------
    def invoke(self, argv, *, stdout=None, stderr=None):
        out = io.StringIO()
        err = io.StringIO()
        rc = admin.main(list(argv), stdout=out, stderr=err)
        return rc, out.getvalue(), err.getvalue(), stdout, stderr

    def parse_line(self, text):
        self.assertEqual(text.count('\n'), 1 if text else 0)
        return json.loads(text) if text else None

    def ok(self, argv, *, tenant=TENANT):
        full = [argv[0], '--db', self.db_path, '--tenant', tenant, *argv[1:]]
        rc, out, err, _, _ = self.invoke(full)
        self.assertEqual(rc, 0, (out, err))
        self.assertEqual(err, '')
        payload = self.parse_line(out)
        self.assertTrue(payload['ok'])
        self.assertTrue(payload['not_yet_ready_for_pilots'])
        self.assertTrue(payload['synthetic_only'])
        self.assertEqual(payload['tenant_id'], tenant)
        self.assertEqual(payload['external_calls'], 0)
        self.assertFalse(payload['network_used'])
        self.assertFalse(payload['sending_performed'])
        self.assertIn('result', payload)
        return payload

    def err(self, argv, *, code, tenant=TENANT):
        full = [argv[0], '--db', self.db_path, '--tenant', tenant, *argv[1:]]
        rc, out, err, _, _ = self.invoke(full)
        self.assertEqual(rc, 2, (out, err))
        self.assertEqual(out, '')
        payload = self.parse_line(err)
        self.assertFalse(payload['ok'])
        self.assertTrue(payload['not_yet_ready_for_pilots'])
        self.assertTrue(payload['synthetic_only'])
        self.assertEqual(payload['error']['code'], code)
        self.assertIsInstance(payload['error']['message'], str)
        self.assertTrue(payload['error']['message'])
        self.assertNotIn(self.db_path, err)
        self.assertNotIn(SECRET_MARKER, err)
        return payload

    def seed_case(self, *, tenant=TENANT, legality='conditional',
                  grants=True, grants_for=('boss-1',)):
        self._fingerprint += 1
        base = self._base
        fingerprint = f'fp_synthetic_{self._fingerprint}'
        with wf.PilotWorkflowStore(self.db_path) as store:
            opened = store.open_case(
                tenant, site_id='site_synthetic', site_label='Synthetic site',
                corridor_label='Synthetic corridor', actor='operator-1',
                signal_ref='sig_synthetic', signal_fingerprint=fingerprint,
                severity='high', signal_observed_at=base, reading_at=base,
                at=base)
            cid = opened['case']['case_id']
            store.record_brief(
                tenant, cid, brief=BRIEF, actor='operator-1',
                decision_ref='dec_synthetic',
                at=base + timedelta(seconds=1))
            store.select_move(
                tenant, cid, move_id='alt_route', actor='operator-1',
                at=base + timedelta(seconds=2))
            if legality is not None:
                store.record_access(
                    tenant, cid, legality=legality,
                    conditions=['daylight only'], pack_version='pack-v1',
                    actor='operator-1', evaluated_at=base,
                    at=base + timedelta(seconds=3))
            if grants:
                for user in grants_for:
                    for gate in wf.GATES:
                        store.grant_approver(
                            tenant, user_id=user, gate=gate,
                            limit_cents=2_000_000, escalation_order=0,
                            actor='admin-1', at=base)
        return cid

    def request_approval(self, cid, *, tenant=TENANT, gate='spend',
                         amount=900_000, payload=None, approver=None):
        kwargs = {
            'gate': gate, 'requested_by': 'operator-1',
            'at': self._base + timedelta(seconds=4),
        }
        if gate == 'spend':
            kwargs['amount_cents'] = amount
            kwargs['payload'] = payload or {'move_id': 'alt_route'}
        elif payload is not None:
            kwargs['payload'] = payload
        if approver is not None:
            kwargs['approver_user_id'] = approver
        with wf.PilotWorkflowStore(self.db_path) as store:
            return store.request_approval(tenant, cid, **kwargs)['approval']

    def approval(self, approval_id, *, tenant=TENANT):
        with wf.PilotWorkflowStore(self.db_path) as store:
            return store.get_approval(tenant, approval_id)

    def pending_ids(self, *, tenant=TENANT):
        with wf.PilotWorkflowStore(self.db_path) as store:
            return [a['approval_id'] for a in
                    store.list_approvals(tenant, status='pending')['items']]

    def timeline(self, cid, *, tenant=TENANT):
        with wf.PilotWorkflowStore(self.db_path) as store:
            return store.list_timeline(tenant, cid)['items']

    def seed_pack(self, *, tenant=TENANT):
        with wp.PilotWorkflowPackStore(self.db_path) as store:
            rules = store.create_rule_pack(
                tenant, jurisdiction='WA synthetic jurisdiction',
                version_label='synthetic-v1',
                source_label='Synthetic caller-supplied source',
                rules=[{
                    'rule_ref': 'R1', 'rule_label': 'Synthetic rule',
                    'effect': 'conditional',
                    'condition_label': 'Synthetic condition',
                    'required_documents': ['Synthetic escort plan'],
                }], actor='operator-1')
            return store.create_permit_pack(
                tenant, draft={
                    'pack_id': 'pack_accessdraft1',
                    'site_label': 'Synthetic site',
                    'corridor_label': 'Synthetic corridor',
                    'route_label': 'Synthetic alternate route',
                    'vehicle_combination': 'Synthetic road train combination',
                    'conditions': {'escort_required': True},
                    'legality': {'decision': 'conditional',
                                 'matched_rule_ids': ['R1']},
                    'documents': [{'label': 'Synthetic cover sheet',
                                   'status': 'draft_placeholder'}],
                },
                rule_pack_id=rules['rule_pack_id'], actor='operator-1')

    def seed_outbox(self):
        base = self._base
        with chaser.PilotWorkflowChaserService(self.db_path) as svc:
            svc.bootstrap_admin(TENANT, 'admin-1')
            for user, capability in (
                    ('op-1', 'can_operate'), ('viewer-1', 'can_view'),
                    ('approver-1', 'can_approve_dispatch')):
                svc.grant_capability(
                    TENANT, 'admin-1', user, capability, at=base)
            thread = svc.create_thread(
                TENANT, 'op-1', chase_id='chs_' + 'a' * 24,
                case_id='case-synthetic-1',
                supplier_contact_label='Synthetic supplier desk',
                subject_label='Synthetic diesel load', at=base)['thread']
            draft = svc.create_draft(
                TENANT, 'op-1', thread['thread_id'], kind='eta_request',
                body='Synthetic ETA request.', at=base)['draft']
            svc.approve_draft(
                TENANT, 'approver-1', draft['draft_id'],
                at=base + timedelta(seconds=1))
            queued = svc.enqueue_draft(
                TENANT, 'op-1', draft['draft_id'],
                at=base + timedelta(seconds=2))['delivery']
            # Kill switch on after queueing so only CLI read-only behaviour
            # prevents a fake dispatch.
            svc.set_sending_enabled(
                TENANT, 'admin-1', True, at=base + timedelta(seconds=3))
            svc.bootstrap_admin(OTHER, 'admin-2')
            svc.grant_capability(
                OTHER, 'admin-2', 'viewer-2', 'can_view', at=base)
        return thread['thread_id'], draft['draft_id'], queued['delivery_id']

    def open_case_cli(self, *, tenant=TENANT, case_id=None,
                      fingerprint='fp_synthetic_a634', site_id='site-a634',
                      severity='high'):
        argv = [
            'open-case',
            '--site-id', site_id,
            '--site-label', 'Synthetic A634 site',
            '--corridor-label', 'Synthetic A634 corridor',
            '--actor', 'operator-1',
            '--signal-ref', 'sig-synthetic-a634',
            '--signal-fingerprint', fingerprint,
            '--severity', severity,
            '--signal-observed-at', self._base.isoformat(),
            '--reading-at', self._base.isoformat(),
            '--at', (self._base + timedelta(seconds=1)).isoformat(),
        ]
        if case_id is not None:
            argv += ['--case-id', case_id]
        return self.ok(argv, tenant=tenant)['result']

    def grant_cli(self, *, user_id='boss-1', gate='spend', actor='admin-1',
                  limit_cents=2_000_000, tenant=TENANT, extra=()):
        argv = [
            'grant-approver',
            '--user-id', user_id,
            '--gate', gate,
            '--actor', actor,
            '--at', (self._base + timedelta(seconds=2)).isoformat(),
            *extra,
        ]
        if limit_cents is not None:
            argv += ['--limit-cents', str(limit_cents)]
        return self.ok(argv, tenant=tenant)['result']

    # -- read commands + tenant isolation ----------------------------------
    def test_list_cases_paging_and_show_timeline_json(self):
        cid1 = self.seed_case(grants=False)
        cid2 = self.seed_case(grants=False)
        listed = self.ok(['list-cases'])
        ids = [c['case_id'] for c in listed['result']['items']]
        self.assertEqual(set(ids), {cid1, cid2})
        self.assertEqual(listed['result']['count'], 2)
        self.assertEqual(listed['result']['tenant_id'], TENANT)
        alias = self.ok(['list', '--limit', '1', '--offset', '1'])
        self.assertEqual(alias['command'], 'list-cases')
        self.assertEqual(alias['result']['count'], 1)
        shown = self.ok(['show-timeline', '--case-id', cid1])
        self.assertEqual(shown['command'], 'show-timeline')
        self.assertEqual(shown['result']['case_id'], cid1)
        self.assertEqual(
            [e['kind'] for e in shown['result']['items']],
            ['case_opened', 'brief_recorded', 'move_selected',
             'access_recorded'])
        self.assertEqual(
            [e['tenant_id'] for e in shown['result']['items']],
            [TENANT] * 4)
        alias_show = self.ok(['show', '--case-id', cid1, '--kind',
                              'access_recorded'])
        self.assertEqual(alias_show['command'], 'show-timeline')
        self.assertEqual(alias_show['result']['count'], 1)
        self.err(['show-timeline', '--case-id', 'wfc_' + '0' * 24],
                 code='not_found')

    def test_tenant_isolation_across_cases_timeline_and_approvals(self):
        cid_a = self.seed_case(tenant=TENANT)
        approval_a = self.request_approval(cid_a)
        cid_b = self.seed_case(tenant=OTHER)
        approval_b = self.request_approval(cid_b, tenant=OTHER)

        only_a = self.ok(['list-cases'])
        self.assertEqual([c['case_id'] for c in only_a['result']['items']],
                         [cid_a])
        only_b = self.ok(['list-cases'], tenant=OTHER)
        self.assertEqual([c['case_id'] for c in only_b['result']['items']],
                         [cid_b])
        self.err(['show-timeline', '--case-id', cid_b],
                 code='not_found', tenant=TENANT)
        self.err(['show-timeline', '--case-id', cid_a],
                 code='not_found', tenant=OTHER)

        pending_a = self.ok(['list-pending-approvals'])
        self.assertEqual(
            [a['approval_id'] for a in pending_a['result']['items']],
            [approval_a['approval_id']])
        pending_b = self.ok(['list-pending-approvals'], tenant=OTHER)
        self.assertEqual(
            [a['approval_id'] for a in pending_b['result']['items']],
            [approval_b['approval_id']])

        # Cross-tenant approve is refused without mutating the other tenant.
        self.err(['approve', '--approval-id', approval_b['approval_id'],
                  '--approver', 'boss-1'], code='not_found', tenant=TENANT)
        self.assertEqual(
            self.approval(approval_b['approval_id'],
                          tenant=OTHER)['status'], 'pending')
        self.assertEqual(
            self.approval(approval_a['approval_id'])['status'], 'pending')

    def test_list_packs_read_only_and_tenant_isolated(self):
        pack = self.seed_pack(tenant=TENANT)
        mine = self.ok(['list-packs'])
        self.assertEqual(mine['result']['count'], 1)
        self.assertEqual(mine['result']['items'][0]['pack_id'],
                         pack['pack_id'])
        self.assertEqual(mine['result']['external_calls'], 0)
        other = self.ok(['list-packs'], tenant=OTHER)
        self.assertEqual(other['result']['count'], 0)
        self.assertEqual(other['result']['items'], [])

    # -- explicit decisions through the engine -----------------------------
    def test_approve_requires_explicit_approver_and_records_decision(self):
        cid = self.seed_case()
        approval = self.request_approval(cid)
        aid = approval['approval_id']
        self.assertEqual(self.approval(aid)['status'], 'pending')
        self.assertEqual(self.pending_ids(), [aid])

        # Omitted approver is an argument error, never implicit auto-approval.
        self.err(['approve', '--approval-id', aid],
                 code='invalid_arguments')
        self.assertEqual(self.approval(aid)['status'], 'pending')

        # Explicit actor without the gate grant is refused by the engine.
        self.err(['approve', '--approval-id', aid, '--approver',
                  'dispatcher-1'], code='forbidden')
        self.assertEqual(self.approval(aid)['status'], 'pending')
        self.assertNotIn(
            'approval_approved',
            [e['kind'] for e in self.timeline(cid)])

        out = self.ok(['approve', '--approval-id', aid, '--approver', 'boss-1',
                       '--reason', 'synthetic approval'])
        self.assertEqual(out['result']['approval']['status'], 'approved')
        self.assertEqual(out['result']['approval']['decided_by'], 'boss-1')
        self.assertEqual(out['result']['case']['status'], 'open')
        self.assertEqual(self.approval(aid)['status'], 'approved')
        self.assertEqual(self.pending_ids(), [])
        kinds = [e['kind'] for e in self.timeline(cid)]
        self.assertIn('approval_requested', kinds)
        self.assertIn('approval_approved', kinds)
        self.assertEqual(
            [i['approval_id'] for i in
             self.ok(['list-pending-approvals'])['result']['items']], [])

    def test_assigned_approver_and_gate_grant_are_not_bypassed(self):
        cid = self.seed_case(grants_for=('boss-1',))
        with wf.PilotWorkflowStore(self.db_path) as store:
            store.grant_approver(
                TENANT, user_id='boss-2', gate='spend',
                limit_cents=2_000_000, actor='admin-1', at=self._base)
        approval = self.request_approval(cid, approver='boss-1')
        aid = approval['approval_id']
        self.assertEqual(approval['approver_user_id'], 'boss-1')

        self.err(['approve', '--approval-id', aid, '--approver', 'boss-2'],
                 code='forbidden')
        self.err(['approve', '--approval-id', aid, '--approver',
                  'dispatcher-1'], code='forbidden')
        self.assertEqual(self.approval(aid)['status'], 'pending')
        self.assertEqual(
            [e['kind'] for e in self.timeline(cid) if
             e['kind'].startswith('approval_')], ['approval_requested'])

        out = self.ok(['approve', '--approval-id', aid, '--approver-id',
                       'boss-1'])
        self.assertEqual(out['result']['approval']['status'], 'approved')
        self.assertEqual(out['result']['approval']['decided_by'], 'boss-1')

    def test_reject_requires_reason_and_records_it(self):
        cid = self.seed_case()
        aid = self.request_approval(cid)['approval_id']

        self.err(['reject', '--approval-id', aid, '--approver', 'boss-1'],
                 code='invalid_arguments')
        self.err(['reject', '--approval-id', aid, '--approver', 'boss-1',
                  '--reason', ''], code='validation_error')
        self.assertEqual(self.approval(aid)['status'], 'pending')

        out = self.ok(['reject', '--approval-id', aid, '--approver', 'boss-1',
                       '--reason', 'synthetic cost not justified'])
        self.assertEqual(out['result']['approval']['status'], 'rejected')
        self.assertEqual(out['result']['approval']['decided_by'], 'boss-1')
        self.assertEqual(out['result']['approval']['decision_reason'],
                         'synthetic cost not justified')
        self.assertEqual(out['result']['case']['status'], 'open')
        self.assertEqual(self.pending_ids(), [])
        kinds = [e['kind'] for e in self.timeline(cid)]
        self.assertIn('approval_rejected', kinds)
        self.assertNotIn('approval_approved', kinds)
        self.err(['approve', '--approval-id', aid, '--approver', 'boss-1'],
                 code='state_blocked')
        self.assertEqual(self.approval(aid)['status'], 'rejected')

    def test_snooze_is_explicit_bounded_and_never_approves(self):
        cid = self.seed_case()
        approval = self.request_approval(cid)
        aid = approval['approval_id']

        self.err(['snooze', '--approval-id', aid],
                 code='invalid_arguments')
        self.assertEqual(self.approval(aid)['status'], 'pending')
        self.assertEqual(self.approval(aid)['snooze_count'], 0)

        first = self.ok(['snooze', '--approval-id', aid, '--approver',
                         'boss-1'])['result']['approval']
        self.assertEqual(first['status'], 'pending')
        self.assertEqual(first['snooze_count'], 1)
        self.assertGreater(first['expires_at'], approval['expires_at'])

        second = self.ok(['snooze', '--approval-id', aid, '--approver-user-id',
                          'boss-1'])['result']['approval']
        self.assertEqual(second['status'], 'pending')
        self.assertEqual(second['snooze_count'], 2)
        self.assertGreater(second['expires_at'], first['expires_at'])

        self.err(['snooze', '--approval-id', aid, '--approver', 'boss-1'],
                 code='state_blocked')
        final = self.approval(aid)
        self.assertEqual(final['status'], 'pending')
        self.assertEqual(final['snooze_count'], 2)
        kinds = [e['kind'] for e in self.timeline(cid)]
        self.assertEqual(kinds.count('approval_snoozed'), 2)
        self.assertNotIn('approval_approved', kinds)
        self.assertEqual(self.pending_ids(), [aid])

    # -- legality gate enforcement (engine dictates) -----------------------
    def test_unknown_and_illegal_legality_blocked_as_engine_dictates(self):
        unknown_cid = self.seed_case(legality='unknown')
        illegal_cid = self.seed_case(legality='illegal')
        with wf.PilotWorkflowStore(self.db_path) as store:
            for gate, payload in (
                    ('dispatch', {'permit_required': True}),
                    ('lodgement', {'pack_version': 'pack-v1'})):
                with self.assertRaises(wf.WorkflowStateError):
                    store.request_approval(
                        TENANT, unknown_cid, gate=gate,
                        requested_by='operator-1', payload=payload,
                        at=self._base + timedelta(seconds=5))
            for gate, payload in (
                    ('dispatch', {'permit_required': False}),
                    ('lodgement', {'pack_version': 'pack-v1'})):
                with self.assertRaises(wf.WorkflowStateError):
                    store.request_approval(
                        TENANT, illegal_cid, gate=gate,
                        requested_by='operator-1', payload=payload,
                        at=self._base + timedelta(seconds=5))

        # The engine permits spend under unknown legality; CLI follows it.
        spend = self.request_approval(unknown_cid)
        out = self.ok(['approve', '--approval-id', spend['approval_id'],
                       '--approver', 'boss-1'])
        self.assertEqual(out['result']['approval']['status'], 'approved')

        # Changing legality after a pending dispatch request voids it and
        # blocks approval; the CLI cannot bypass that.
        changed_cid = self.seed_case(legality='conditional')
        dispatch = self.request_approval(
            changed_cid, gate='dispatch', payload={'permit_required': False})
        with wf.PilotWorkflowStore(self.db_path) as store:
            result = store.record_access(
                TENANT, changed_cid, legality='unknown', conditions=[],
                pack_version='pack-v1', actor='operator-2',
                evaluated_at=self._base,
                at=self._base + timedelta(seconds=5))
        self.assertIn(dispatch['approval_id'], result['voided_approvals'])
        self.assertEqual(
            self.approval(dispatch['approval_id'])['status'], 'voided')
        self.err(['approve', '--approval-id', dispatch['approval_id'],
                  '--approver', 'boss-1'], code='state_blocked')
        self.assertNotIn(
            'approval_approved',
            [e['kind'] for e in self.timeline(changed_cid)])

    # -- dry-run chaser outbox ---------------------------------------------
    def test_outbox_listing_is_dry_run_and_sends_nothing(self):
        thread_id, draft_id, delivery_id = self.seed_outbox()
        with chaser.PilotWorkflowChaserService(self.db_path) as svc:
            before_events = svc.list_events(TENANT, 'viewer-1')['items']
        self.assertTrue(any(e['action'] == 'delivery_queued'
                            for e in before_events))
        self.assertFalse(any(e['action'] == 'delivery_dispatched_fake'
                             for e in before_events))

        out = self.ok(['list-outbox', '--actor', 'viewer-1'])
        self.assertTrue(out['dry_run'])
        self.assertEqual(out['command'], 'list-outbox')
        self.assertEqual(out['result']['tenant_id'], TENANT)
        self.assertEqual(out['result']['count'], 1)
        item = out['result']['items'][0]
        self.assertEqual(item['delivery_id'], delivery_id)
        self.assertEqual(item['thread_id'], thread_id)
        self.assertEqual(item['draft_id'], draft_id)
        self.assertEqual(item['status'], 'queued')
        self.assertEqual(item['provider'], 'fake')

        with chaser.PilotWorkflowChaserService(self.db_path) as svc:
            current = svc.list_outbox(TENANT, 'viewer-1')['items'][0]
            after_events = svc.list_events(TENANT, 'viewer-1')['items']
            settings = svc.get_settings(TENANT, 'admin-1')
            self.assertEqual(current['status'], 'queued')
            self.assertIsNone(current['dispatched_at'])
            self.assertTrue(settings['sending_enabled'])
            self.assertEqual([e['action'] for e in after_events],
                             [e['action'] for e in before_events])
            self.assertNotIn('delivery_dispatched_fake',
                             [e['action'] for e in after_events])

        # Other tenant sees nothing; actor without can_view is refused.
        other = self.ok(['list-outbox', '--actor', 'viewer-2'], tenant=OTHER)
        self.assertEqual(other['result']['count'], 0)
        self.err(['list-chaser-outbox', '--actor', 'nobody-1'],
                 code='forbidden')
        self.assertEqual(
            self.ok(['outbox', '--actor', 'viewer-1'])['command'],
            'list-outbox')

    # -- fixed secret-free JSON errors -------------------------------------
    def test_errors_are_fixed_single_line_json_without_secret_or_path_echo(self):
        rc, out, err, _, _ = self.invoke(
            ['frobnicate-' + SECRET_MARKER, '--db', self.db_path,
             '--tenant', TENANT])
        self.assertEqual(rc, 2)
        self.assertEqual(out, '')
        payload = self.parse_line(err)
        self.assertEqual(payload['error']['code'], 'invalid_arguments')
        self.assertEqual(payload['error']['message'],
                         'invalid command arguments')

        for argv in (
                ['list-cases', '--db', self.db_path],
                ['--db', self.db_path, '--tenant', TENANT],
                ['approve', '--db', self.db_path, '--tenant', TENANT,
                 '--approval-id', 'apr_' + '0' * 24]):
            rc, out, err, _, _ = self.invoke(argv)
            self.assertEqual(rc, 2)
            self.assertEqual(out, '')
            payload = self.parse_line(err)
            self.assertEqual(payload['error']['code'], 'invalid_arguments')
            self.assertNotIn(SECRET_MARKER, err)
            self.assertNotIn(self.db_path, err)

        secret_tenant = 'sk-' + SECRET_MARKER
        rc, out, err, _, _ = self.invoke(
            ['list-outbox', '--db', self.db_path, '--tenant',
             secret_tenant, '--actor', 'viewer-1'])
        self.assertEqual(rc, 2)
        self.assertEqual(out, '')
        payload = self.parse_line(err)
        self.assertEqual(payload['error']['code'], 'secret_rejected')
        self.assertNotIn(SECRET_MARKER, err)
        self.assertNotIn(secret_tenant, err)
        self.assertNotIn(self.db_path, err)

        # A secret-shaped invalid tenant is also fixed JSON without echo.
        invalid_tenant = 'token=' + SECRET_MARKER
        rc, out, err, _, _ = self.invoke(
            ['list-cases', '--db', self.db_path, '--tenant', invalid_tenant])
        self.assertEqual(rc, 2)
        self.assertEqual(out, '')
        payload = self.parse_line(err)
        self.assertEqual(payload['error']['code'], 'validation_error')
        self.assertNotIn(SECRET_MARKER, err)
        self.assertNotIn(invalid_tenant, err)
        self.assertNotIn(self.db_path, err)

        cid = self.seed_case()
        aid = self.request_approval(cid)['approval_id']
        secret_reason = 'password=' + SECRET_MARKER
        rc, out, err, _, _ = self.invoke(
            ['reject', '--db', self.db_path, '--tenant', TENANT,
             '--approval-id', aid, '--approver', 'boss-1',
             '--reason', secret_reason])
        self.assertEqual(rc, 2)
        self.assertEqual(out, '')
        payload = self.parse_line(err)
        self.assertEqual(payload['error']['code'], 'secret_rejected')
        self.assertNotIn(SECRET_MARKER, err)
        self.assertNotIn(secret_reason, err)
        self.assertNotIn(self.db_path, err)
        self.assertEqual(self.approval(aid)['status'], 'pending')

        # Tenant-id alias is accepted on success.
        rc, out, err, _, _ = self.invoke(
            ['list-cases', '--db', self.db_path, '--tenant-id', TENANT])
        self.assertEqual(rc, 0)
        self.assertEqual(err, '')
        self.assertTrue(self.parse_line(out)['ok'])

    # -- A634 case / request / grant commands ------------------------------
    def test_open_case_command_is_tenant_scoped_and_idempotent(self):
        cid = 'wfc_' + '1' * 24
        opened = self.open_case_cli(case_id=cid)
        self.assertTrue(opened['created'])
        case = opened['case']
        self.assertEqual(case['case_id'], cid)
        self.assertEqual(case['tenant_id'], TENANT)
        self.assertEqual(case['site_id'], 'site-a634')
        self.assertEqual(case['site_label'], 'Synthetic A634 site')
        self.assertEqual(case['corridor_label'], 'Synthetic A634 corridor')
        self.assertEqual(case['severity'], 'high')
        self.assertEqual(case['status'], 'open')

        duplicate = self.open_case_cli(
            case_id='wfc_' + '2' * 24, fingerprint='fp_synthetic_a634')
        self.assertFalse(duplicate['created'])
        self.assertEqual(duplicate['case']['case_id'], cid)

        own = self.ok(['list-cases'])['result']
        self.assertEqual(own['tenant_id'], TENANT)
        self.assertEqual(own['count'], 1)
        self.assertEqual([c['case_id'] for c in own['items']], [cid])
        other = self.ok(['list-cases'], tenant=OTHER)['result']
        self.assertEqual(other['count'], 0)
        self.assertEqual(other['items'], [])
        self.err(['show-timeline', '--case-id', cid],
                 code='not_found', tenant=OTHER)
        shown = self.ok(['show-timeline', '--case-id', cid])['result']
        self.assertEqual([e['kind'] for e in shown['items']], ['case_opened'])
        self.assertEqual(shown['items'][0]['actor'], 'operator-1')
        self.assertEqual(shown['items'][0]['detail']['site_id'], 'site-a634')

    def test_grant_approver_request_approval_and_approve_end_to_end(self):
        cid = self.open_case_cli(
            case_id='wfc_' + '3' * 24)['case']['case_id']
        grant = self.grant_cli()
        self.assertEqual(grant['tenant_id'], TENANT)
        self.assertEqual(grant['user_id'], 'boss-1')
        self.assertEqual(grant['gate'], 'spend')
        self.assertEqual(grant['capability'], 'can_approve_spend')
        self.assertEqual(grant['limit_cents'], 2_000_000)
        self.assertTrue(grant['active'])
        with wf.PilotWorkflowStore(self.db_path) as store:
            grants = store.list_grants(TENANT, gate='spend')['items']
        self.assertEqual(
            [(g['user_id'], g['active']) for g in grants],
            [('boss-1', True)])

        requested = self.ok([
            'request-approval', '--case-id', cid, '--gate', 'spend',
            '--requested-by', 'operator-1', '--amount-cents', '900000',
            '--currency', 'AUD',
            '--payload', json.dumps({'move_id': 'alt_route'}),
            '--approver', 'boss-1',
            '--at', (self._base + timedelta(seconds=4)).isoformat(),
        ])
        approval = requested['result']['approval']
        aid = approval['approval_id']
        self.assertEqual(approval['status'], 'pending')
        self.assertEqual(approval['gate'], 'spend')
        self.assertEqual(approval['amount_cents'], 900_000)
        self.assertEqual(approval['currency'], 'AUD')
        self.assertEqual(approval['requested_by'], 'operator-1')
        self.assertEqual(approval['approver_user_id'], 'boss-1')
        self.assertTrue(approval['human_decision_required'])
        self.assertFalse(approval['auto_approved'])
        self.assertEqual(approval['external_calls'], 0)
        self.assertEqual(self.approval(aid)['status'], 'pending')
        kinds = [e['kind'] for e in self.timeline(cid)]
        self.assertEqual(kinds, ['case_opened', 'approval_requested'])
        pending = self.ok(['list-pending-approvals'])['result']
        self.assertEqual(pending['count'], 1)
        self.assertEqual(pending['items'][0]['approval_id'], aid)

        # An ungranted human cannot decide this pending approval.
        self.err(['approve', '--approval-id', aid, '--approver',
                  'dispatcher-1'], code='forbidden')
        self.assertEqual(self.approval(aid)['status'], 'pending')
        self.assertNotIn('approval_approved',
                         [e['kind'] for e in self.timeline(cid)])

        decided = self.ok([
            'approve', '--approval-id', aid, '--approver', 'boss-1',
            '--reason', 'synthetic A634 tabletop approval',
        ])['result']
        self.assertEqual(decided['approval']['status'], 'approved')
        self.assertEqual(decided['approval']['decided_by'], 'boss-1')
        self.assertEqual(decided['case']['status'], 'open')
        self.assertEqual(self.approval(aid)['status'], 'approved')
        self.assertEqual(self.pending_ids(), [])
        kinds = [e['kind'] for e in self.timeline(cid)]
        self.assertEqual(kinds.count('approval_requested'), 1)
        self.assertEqual(kinds.count('approval_approved'), 1)
        self.assertLess(kinds.index('approval_requested'),
                        kinds.index('approval_approved'))

        revoked = self.grant_cli(extra=('--revoke',))
        self.assertFalse(revoked['active'])
        with wf.PilotWorkflowStore(self.db_path) as store:
            grants = store.list_grants(TENANT, gate='spend')['items']
        self.assertFalse(grants[0]['active'])

    def test_ungranted_approver_rejected_then_request_grant_approve_flow(self):
        cid = self.open_case_cli(
            case_id='wfc_' + '4' * 24)['case']['case_id']
        approval = self.ok([
            'request-approval', '--case-id', cid, '--gate', 'dispatch',
            '--requested-by', 'operator-1', '--payload', '{}',
            '--at', (self._base + timedelta(seconds=4)).isoformat(),
        ])['result']['approval']
        aid = approval['approval_id']
        self.assertEqual(approval['status'], 'pending')
        self.assertEqual(approval['gate'], 'dispatch')
        self.assertIsNone(approval['approver_user_id'])
        self.assertFalse(approval['auto_approved'])
        self.assertEqual(self.pending_ids(), [aid])

        # Before any grant, both the named would-be approver and another
        # operator are refused by the engine and the request stays pending.
        self.err(['approve', '--approval-id', aid, '--approver', 'boss-1'],
                 code='forbidden')
        self.err(['approve', '--approval-id', aid, '--approver',
                  'dispatcher-1'], code='forbidden')
        self.assertEqual(self.approval(aid)['status'], 'pending')
        kinds = [e['kind'] for e in self.timeline(cid)]
        self.assertIn('approval_requested', kinds)
        self.assertNotIn('approval_approved', kinds)
        self.assertNotIn('approval_rejected', kinds)

        # Explicit human grant-approver action then explicit human approval.
        grant = self.grant_cli(
            user_id='boss-1', gate='dispatch', limit_cents=2_000_000)
        self.assertEqual(grant['capability'], 'can_approve_dispatch')
        self.assertTrue(grant['active'])
        decided = self.ok([
            'approve', '--approval-id', aid, '--approver', 'boss-1',
            '--reason', 'synthetic A634 grant then approve',
        ])['result']
        self.assertEqual(decided['approval']['status'], 'approved')
        self.assertEqual(decided['approval']['decided_by'], 'boss-1')
        self.assertEqual(decided['case']['status'], 'in_execution')
        self.assertEqual(self.approval(aid)['status'], 'approved')
        self.assertEqual(self.pending_ids(), [])
        kinds = [e['kind'] for e in self.timeline(cid)]
        self.assertEqual(kinds.count('approval_requested'), 1)
        self.assertEqual(kinds.count('approval_approved'), 1)
        self.assertLess(kinds.index('approval_requested'),
                        kinds.index('approval_approved'))

    def test_foreign_tenant_cannot_see_or_act_on_case_or_approval(self):
        cid = self.open_case_cli(
            case_id='wfc_' + '5' * 24)['case']['case_id']
        self.assertEqual(
            self.ok(['list-cases'], tenant=OTHER)['result']['count'], 0)
        self.err(['show-timeline', '--case-id', cid],
                 code='not_found', tenant=OTHER)
        self.err([
            'request-approval', '--case-id', cid, '--gate', 'spend',
            '--requested-by', 'operator-other', '--amount-cents', '900000',
            '--approver', 'boss-other',
            '--at', (self._base + timedelta(seconds=3)).isoformat(),
        ], code='not_found', tenant=OTHER)
        with wf.PilotWorkflowStore(self.db_path) as store:
            self.assertEqual(store.list_approvals(TENANT)['count'], 0)
            self.assertEqual(store.list_approvals(OTHER)['count'], 0)
            self.assertEqual(
                [e['kind'] for e in
                 store.list_timeline(TENANT, cid)['items']], ['case_opened'])

        self.grant_cli()
        approval = self.ok([
            'request-approval', '--case-id', cid, '--gate', 'spend',
            '--requested-by', 'operator-1', '--amount-cents', '900000',
            '--approver', 'boss-1',
            '--at', (self._base + timedelta(seconds=4)).isoformat(),
        ])['result']['approval']
        aid = approval['approval_id']
        self.assertEqual(
            self.ok(['list-pending-approvals'],
                    tenant=OTHER)['result']['count'], 0)
        self.grant_cli(user_id='boss-1', tenant=OTHER)
        self.err(['approve', '--approval-id', aid, '--approver', 'boss-1'],
                 code='not_found', tenant=OTHER)
        self.assertEqual(self.approval(aid)['status'], 'pending')
        with wf.PilotWorkflowStore(self.db_path) as store:
            self.assertEqual(store.list_approvals(OTHER)['count'], 0)
            self.assertEqual(
                len(store.list_grants(TENANT, gate='spend')['items']), 1)
            self.assertEqual(
                len(store.list_grants(OTHER, gate='spend')['items']), 1)

    def test_new_commands_fixed_secret_free_errors_without_mutation(self):
        common = [
            '--site-id', 'site-a634', '--site-label', 'Synthetic A634 site',
            '--corridor-label', 'Synthetic A634 corridor',
            '--actor', 'operator-1',
        ]
        self.err(['open-case', *common, '--case-id', 'not-a-case'],
                 code='validation_error')
        self.err(['open-case', '--site-id', 'site-a634',
                  '--site-label', 'password=' + SECRET_MARKER,
                  '--corridor-label', 'Synthetic A634 corridor',
                  '--actor', 'operator-1'], code='secret_rejected')
        with wf.PilotWorkflowStore(self.db_path) as store:
            self.assertEqual(store.list_cases(TENANT)['count'], 0)
            self.assertEqual(store.list_grants(TENANT)['items'], [])

        cid = self.open_case_cli(
            case_id='wfc_' + '6' * 24)['case']['case_id']
        self.err(['request-approval', '--case-id', 'not-a-case',
                  '--gate', 'spend', '--requested-by', 'operator-1',
                  '--amount-cents', '900000'], code='validation_error')
        self.err(['request-approval', '--case-id', 'wfc_' + '0' * 24,
                  '--gate', 'spend', '--requested-by', 'operator-1',
                  '--amount-cents', '900000'], code='not_found')
        self.err(['request-approval', '--case-id', cid, '--gate', 'spend',
                  '--requested-by', 'operator-1', '--amount-cents', '900000',
                  '--approval-id', 'not-an-approval'],
                 code='validation_error')
        self.err(['request-approval', '--case-id', cid, '--gate', 'spend',
                  '--requested-by', 'operator-1', '--amount-cents', '900000',
                  '--payload', '{not-json'], code='validation_error')
        self.err(['request-approval', '--case-id', cid, '--gate', 'spend',
                  '--requested-by', 'operator-1', '--amount-cents', '900000',
                  '--payload', json.dumps({'move_id': 'token=' + SECRET_MARKER})],
                 code='secret_rejected')
        self.err(['request-approval', '--case-id', cid, '--gate',
                  'not-a-gate', '--requested-by', 'operator-1'],
                 code='validation_error')
        self.err(['grant-approver', '--user-id', 'bad user',
                  '--gate', 'spend', '--actor', 'admin-1'],
                 code='validation_error')
        self.err(['grant-approver', '--user-id', 'boss-1',
                  '--gate', 'not-a-gate', '--actor', 'admin-1'],
                 code='validation_error')
        self.err(['grant-approver', '--user-id', 'boss-1',
                  '--gate', 'spend', '--actor', 'admin-1',
                  '--limit-cents=-1'], code='validation_error')
        self.err(['grant-approver', '--user-id', 'sk-' + SECRET_MARKER,
                  '--gate', 'spend', '--actor', 'admin-1'],
                 code='validation_error')

        with wf.PilotWorkflowStore(self.db_path) as store:
            self.assertEqual(store.list_cases(TENANT)['count'], 1)
            self.assertEqual(store.list_approvals(TENANT)['count'], 0)
            self.assertEqual(store.list_grants(TENANT)['items'], [])
            self.assertEqual(
                [e['kind'] for e in
                 store.list_timeline(TENANT, cid)['items']], ['case_opened'])
        self.assertEqual(self.pending_ids(), [])

    # -- module hygiene -----------------------------------------------------
    def test_module_uses_stdlib_argparse_only_and_calls_no_sending_api(self):
        source = Path(admin.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0]
                                for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level and not node.module:
                    imported.update(alias.name.split('.')[0]
                                    for alias in node.names)
                else:
                    imported.add((node.module or '').split('.')[0])
        self.assertTrue(imported <= {
            '__future__', 'argparse', 'json', 'sys', 'pilot_workflow',
            'pilot_workflow_pack', 'pilot_workflow_chaser'}, imported)
        self.assertNotIn(
            imported & {'socket', 'ssl', 'http', 'urllib', 'requests',
                        'httpx', 'smtplib', 'email', 'subprocess',
                        'asyncio', 'threading', 'schedule', 'time'},
            imported)
        called = {
            node.func.attr for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
        } | {
            node.func.id for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
        }
        self.assertFalse(called & FORBIDDEN_CALLS, called & FORBIDDEN_CALLS)
        self.assertIn('parse_args', source)
        self.assertIn('dry_run', source)


if __name__ == '__main__':
    unittest.main()

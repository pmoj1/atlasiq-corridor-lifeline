"""A635 synthetic pilot operator end-to-end drill proof (CLI entry points only).

Synthetic temp SQLite/JSON under SSD TMPDIR only; no real accounts,
customers, suppliers, authorities, licences, prices or secrets, and no
network, email, sending, dispatch, spending, provider/LLM calls, scheduler
or deployment. **NOT YET READY FOR PILOTS** retained.

Drill surface audited on ``origin/main`` at claim time (A635 claim
``7c38f317212fbb2eee7c5d2915d92352048d8ccd`` on main
``9d74df7fc5cf90cf195d3275747e44e047c5cec7``); no sibling A634 workflow
commands are used or assumed:

* ``python -m corridor_lifeline.pilot_closure_admin``: ``ingest``,
  ``list-open``, ``predict``, ``record-prediction``, ``calibration``.
* ``python -m corridor_lifeline.pilot_bridge_admin``: ``sync``, ``status``.
* ``python -m corridor_lifeline.pilot_workflow_admin``:
  ``list-pending-approvals``, ``show-timeline``, ``approve``,
  ``list-outbox``.

Honest residuals (documented instead of editing production):
1. There is no CLI command on origin/main to provision workflow approver
   grants or chaser capabilities. The test seeds those backend-admin records
   through the public ``PilotWorkflowStore.grant_approver`` and
   ``PilotWorkflowChaserService.bootstrap_admin``/``grant_capability`` APIs;
   every operator-facing step and the human approval decision itself goes
   through the CLI module entry points only.
2. There is no CLI command on origin/main to create a chaser thread/draft or
   queue a fake outbox entry. The test seeds one synthetic fake outbox entry
   through public ``PilotWorkflowChaserService`` APIs to exercise the
   existing read-only ``list-outbox`` CLI; the CLI must show it queued with
   ``provider=fake`` and dispatch nothing.
3. There is no explicit ``record-outcome`` CLI command. The existing
   ``closure_ml`` outcome mechanism is disappearance from a later snapshot
   of the same source: after ``record-prediction``, ``pilot_closure_admin
   ingest`` of an empty snapshot reopens the event with the elapsed duration
   and scores the prediction; ``calibration`` then reflects that outcome.
   Predictions remain early uncalibrated estimates (``calibrated=false``).
4. The local closure audit SQLite store is single-operator/global and has no
   tenant column; tenant isolation is enforced and asserted on workflow cases,
   approvals, timelines and chaser outbox/capabilities. There is no CLI
   command to close/stand down a workflow case after dispatch approval, so the
   approved case remains in the engine's ``in_execution`` state without any
   actual dispatch, send or spend.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from corridor_lifeline import closure_ml
from corridor_lifeline import pilot_workflow as workflow
from corridor_lifeline import pilot_workflow_chaser as chaser

REPO_ROOT = Path(__file__).resolve().parent.parent
TENANT_A = 'ten_a635_alpha'
TENANT_B = 'ten_a635_bravo'
OPERATOR_A = 'operator-a635'
APPROVER_A = 'approver-a635'
VIEWER_A = 'viewer-a635'
ADMIN_A = 'admin-a635'
VIEWER_B = 'viewer-b635'
CLOSURE_ID = 'syn-a635-alpha'
SOURCE = 'synthetic-a635-feed'
SECRET_MARKER = 'SYNTHETIC-A635-SECRET-MARKER-4b2e'
CHASE_ID = 'chs_' + 'b' * 24


class PilotOperatorEndToEndDrillTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a635-')
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.wf_db = str(self.root / 'workflow.sqlite3')
        self.closure_db = str(self.root / 'closure.sqlite3')
        now = datetime.now(timezone.utc).replace(microsecond=0)
        # Fresh synthetic observation timestamps for the human approval gate;
        # 1 minute before now is well inside the default 120/240 min windows.
        self.observed_at = (now - timedelta(minutes=1)).isoformat()
        self.outcome_at = (
            datetime.fromisoformat(self.observed_at)
            + timedelta(days=7)).isoformat()
        self.record = {
            'closure_id': CLOSURE_ID,
            'road': 'Synthetic A635 Highway',
            'segment': 'Synthetic A635 Flood Segment',
            'cause': 'Cyclone flooding',
            'restriction_type': 'Closed',
            'source_url': 'https://synthetic.invalid/a635/feed',
            'first_seen_closed_at': self.observed_at,
            'last_seen_closed_at': self.observed_at,
        }
        self.snapshot = self.write_json('snapshot.json', {
            'source': SOURCE,
            'observed_at': self.observed_at,
            'records': [self.record],
        })
        self.empty_snapshot = self.write_json('outcome-empty.json', [])
        env = os.environ.copy()
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        env['TMPDIR'] = str(self.root)
        env['OPENAI_API_KEY'] = ''
        env['OPENAI_MODEL'] = ''
        self.env = env

    def write_json(self, name, payload):
        path = self.root / name
        path.write_text(json.dumps(payload), encoding='utf-8')
        return str(path)

    def cli(self, module, *args):
        return subprocess.run(
            [sys.executable, '-m', f'corridor_lifeline.{module}', *args],
            cwd=str(REPO_ROOT), env=self.env, capture_output=True, text=True,
            timeout=30)

    def assert_secret_free(self, text):
        self.assertNotIn(SECRET_MARKER, text)
        self.assertNotIn('Traceback', text)
        self.assertNotIn('File "', text)
        self.assertNotIn('sqlite3', text)
        self.assertNotIn('usage:', text)
        self.assertNotIn(self.wf_db, text)
        self.assertNotIn(self.closure_db, text)

    def cli_ok(self, module, *args):
        proc = self.cli(module, *args)
        self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))
        self.assertEqual(proc.stderr, '')
        self.assertTrue(proc.stdout.endswith('\n'))
        self.assertEqual(proc.stdout.count('\n'), 1)
        payload = json.loads(proc.stdout)
        self.assertIsInstance(payload, dict)
        self.assert_secret_free(proc.stdout)
        self.assertNotIn('external_calls": 1', proc.stdout)
        return payload

    def cli_err(self, module, *args):
        proc = self.cli(module, *args)
        self.assertEqual(proc.returncode, 2, (proc.stdout, proc.stderr))
        self.assertEqual(proc.stdout, '')
        self.assertTrue(proc.stderr.endswith('\n'))
        self.assertEqual(proc.stderr.count('\n'), 1)
        self.assert_secret_free(proc.stderr)
        self.assert_secret_free(proc.stdout)
        payload = json.loads(proc.stderr)
        self.assertIsInstance(payload, dict)
        return payload

    def seed_grants(self):
        """Backend provisioning gap: no grants CLI exists on origin/main."""
        with workflow.PilotWorkflowStore(self.wf_db) as store:
            store.grant_approver(
                TENANT_A, user_id=APPROVER_A, gate='dispatch',
                limit_cents=5_000_000, actor=ADMIN_A,
                at=self.observed_at)
            grants = store.list_grants(TENANT_A)['items']
            self.assertEqual(len(grants), 1)
            self.assertEqual(grants[0]['user_id'], APPROVER_A)
            self.assertEqual(grants[0]['gate'], 'dispatch')
            self.assertTrue(grants[0]['active'])
            settings = store.get_settings(TENANT_A)
            self.assertFalse(settings['allow_self_approve_below_threshold'])

    def seed_fake_outbox(self, case_id):
        """Provisioning gap: no CLI creates chaser threads/drafts/outbox."""
        with chaser.PilotWorkflowChaserService(self.wf_db) as service:
            service.bootstrap_admin(TENANT_A, ADMIN_A, at=self.observed_at)
            service.grant_capability(
                TENANT_A, ADMIN_A, OPERATOR_A, 'can_operate',
                at=self.observed_at)
            service.grant_capability(
                TENANT_A, ADMIN_A, VIEWER_A, 'can_view',
                at=self.observed_at)
            service.bootstrap_admin(TENANT_B, 'admin-b635',
                                    at=self.observed_at)
            service.grant_capability(
                TENANT_B, 'admin-b635', VIEWER_B, 'can_view',
                at=self.observed_at)
            thread = service.create_thread(
                TENANT_A, OPERATOR_A, chase_id=CHASE_ID, case_id=case_id,
                supplier_contact_label='Synthetic A635 supplier desk',
                subject_label='Synthetic A635 drill chase',
                channel='email', at=self.observed_at)['thread']
            draft = service.create_draft(
                TENANT_A, OPERATOR_A, thread['thread_id'],
                kind='eta_request',
                body='Synthetic A635 ETA request draft.',
                at=self.observed_at)['draft']
            service.approve_draft(
                TENANT_A, OPERATOR_A, draft['draft_id'],
                at=self.observed_at)
            delivery = service.enqueue_draft(
                TENANT_A, OPERATOR_A, draft['draft_id'],
                at=self.observed_at)['delivery']
            # Kill switch ON to prove the CLI outbox read still sends nothing.
            service.set_sending_enabled(
                TENANT_A, ADMIN_A, True, at=self.observed_at)
            events = service.list_events(TENANT_A, VIEWER_A)['items']
            self.assertTrue(any(e['action'] == 'delivery_queued'
                                for e in events))
            self.assertFalse(any(e['action'] == 'delivery_dispatched_fake'
                                 for e in events))
        return thread['thread_id'], draft['draft_id'], delivery['delivery_id']

    def test_operator_end_to_end_drill_with_tenant_isolation(self):
        self.seed_grants()

        # -- 1. closure_admin ingest + predict (uncalibrated labels) --------
        ingested = self.cli_ok(
            'pilot_closure_admin', 'ingest', '--db', self.closure_db,
            '--source', SOURCE, '--observed-at', self.observed_at,
            '--snapshot', self.snapshot)
        self.assertEqual(ingested['status'], 'ok')
        self.assertEqual(ingested['source'], SOURCE)
        self.assertEqual(ingested['observed_at'], self.observed_at)
        self.assertEqual(ingested['record_count'], 1)
        self.assertFalse(ingested['duplicate_snapshot'])
        self.assertEqual(len(ingested['opened']), 1)
        self.assertEqual(ingested['updated'], [])
        self.assertEqual(ingested['reopened'], [])
        event_id = ingested['opened'][0]
        opened_list = self.cli_ok(
            'pilot_closure_admin', 'list-open', '--db', self.closure_db)
        self.assertEqual(opened_list['count'], 1)
        self.assertEqual(opened_list['items'][0]['id'], event_id)
        self.assertEqual(opened_list['items'][0]['cause_group'],
                         'flood_cyclone')

        prediction = self.cli_ok(
            'pilot_closure_admin', 'predict', '--cause',
            self.record['cause'])
        self.assertEqual(prediction['status'], 'ok')
        self.assertEqual(prediction['cause_group'], 'flood_cyclone')
        self.assertEqual(prediction['label'],
                         closure_ml.EARLY_ESTIMATE_LABEL)
        self.assertEqual(prediction['label'],
                         'early_estimate_not_calibrated')
        self.assertFalse(prediction['calibrated'])
        self.assertEqual(
            prediction['sample_size'],
            len(closure_ml.SEED_DURATIONS_DAYS['flood_cyclone']))
        self.assertGreater(prediction['sample_size'], 0)
        self.assertGreater(prediction['p50_total_days'], 0)
        self.assertGreaterEqual(prediction['p80_total_days'],
                                prediction['p50_total_days'])

        recorded = self.cli_ok(
            'pilot_closure_admin', 'record-prediction', '--db',
            self.closure_db, '--event-id', str(event_id), '--issued-at',
            self.observed_at, '--runway-hours', '72')
        self.assertEqual(recorded['status'], 'ok')
        self.assertEqual(recorded['event_id'], event_id)
        self.assertGreater(recorded['prediction_id'], 0)
        self.assertEqual(recorded['cause_group'], 'flood_cyclone')
        self.assertEqual(recorded['label'],
                         closure_ml.EARLY_ESTIMATE_LABEL)
        self.assertFalse(recorded['calibrated'])
        self.assertEqual(recorded['sample_size'],
                         prediction['sample_size'])
        self.assertIn('breach_probability', recorded)

        calibration_before = self.cli_ok(
            'pilot_closure_admin', 'calibration', '--db', self.closure_db)
        self.assertEqual(calibration_before['status'], 'ok')
        self.assertEqual(calibration_before['scored_count'], 0)
        self.assertIsNone(calibration_before['median_abs_pct_error'])
        self.assertIsNone(calibration_before['p80_coverage'])
        self.assertEqual(calibration_before['label'],
                         closure_ml.EARLY_ESTIMATE_LABEL)
        self.assertFalse(calibration_before['calibrated'])
        self.assertEqual(calibration_before['event_counts'],
                         {'open': 1, 'reopened': 0})
        self.assertEqual(calibration_before['prediction_counts'],
                         {'total': 1, 'scored': 0, 'unscored': 1})

        # -- 2. bridge_admin status before sync + sync pending approval -----
        status_missing = self.cli_ok(
            'pilot_bridge_admin', 'status', '--closure-id', CLOSURE_ID,
            '--tenant', TENANT_A, '--workflow-db', self.wf_db)
        self.assertTrue(status_missing['ok'])
        self.assertEqual(status_missing['command'], 'status')
        self.assertTrue(status_missing['not_yet_ready_for_pilots'])
        self.assertTrue(status_missing['synthetic_only'])
        self.assertEqual(status_missing['external_calls'], 0)
        self.assertFalse(status_missing['network_used'])
        self.assertFalse(status_missing['found'])
        self.assertEqual(status_missing['case_count'], 0)
        self.assertEqual(status_missing['cases'], [])
        self.assertEqual(status_missing['approvals'], [])
        self.assertIsNone(status_missing['case_id'])
        self.assertIsNone(status_missing['approval_id'])

        synced = self.cli_ok(
            'pilot_bridge_admin', 'sync', '--snapshot', self.snapshot,
            '--closure-id', CLOSURE_ID, '--tenant', TENANT_A,
            '--user', OPERATOR_A, '--workflow-db', self.wf_db,
            '--closure-db', self.closure_db)
        self.assertTrue(synced['ok'])
        self.assertEqual(synced['status'], 'ok')
        self.assertEqual(synced['command'], 'sync')
        self.assertTrue(synced['not_yet_ready_for_pilots'])
        self.assertTrue(synced['synthetic_only'])
        self.assertFalse(synced['network_used'])
        self.assertEqual(synced['external_calls'], 0)
        self.assertEqual(synced['tenant_id'], TENANT_A)
        self.assertEqual(synced['closure_id'], CLOSURE_ID)
        self.assertEqual(synced['closure_status'], 'open')
        self.assertEqual(synced['closure_phase'], 'open')
        self.assertTrue(synced['created'])
        self.assertTrue(synced['updated'])
        self.assertTrue(synced['approval_created'])
        self.assertEqual(synced['voided_approvals'], [])
        self.assertEqual(synced['label'],
                         closure_ml.EARLY_ESTIMATE_LABEL)
        self.assertFalse(synced['calibrated'])
        self.assertEqual(synced['sample_size'], prediction['sample_size'])
        self.assertEqual(synced['cause_group'], 'flood_cyclone')
        self.assertTrue(synced['not_yet_ready_for_pilots'])
        self.assertTrue(synced['human_approval_required'])
        self.assertFalse(synced['auto_approval'])
        self.assertEqual(synced['prediction']['label'],
                         closure_ml.EARLY_ESTIMATE_LABEL)
        self.assertFalse(synced['prediction']['calibrated'])
        self.assertEqual(synced['prediction']['sample_size'],
                         prediction['sample_size'])
        self.assertEqual(synced['prediction']['p50_total_days'],
                         prediction['p50_total_days'])
        self.assertEqual(synced['prediction']['p80_total_days'],
                         prediction['p80_total_days'])
        # Same snapshot already ingested above: idempotent duplicate no-op.
        self.assertTrue(synced['closure_ingest']['duplicate_snapshot'])
        self.assertEqual(synced['closure_ingest']['opened'], [])
        self.assertEqual(synced['closure_ingest']['reopened'], [])

        case_id = synced['case_id']
        approval_id = synced['approval_id']
        self.assertTrue(case_id)
        self.assertTrue(approval_id)
        self.assertEqual(synced['case_status'], 'awaiting_approval')
        self.assertEqual(synced['approval_status'], 'pending')
        self.assertEqual(synced['approval_gate'], 'dispatch')
        case = synced['case']
        approval = synced['approval']
        self.assertEqual(case['tenant_id'], TENANT_A)
        self.assertEqual(case['status'], 'awaiting_approval')
        self.assertEqual(case['site_label'], self.record['segment'])
        self.assertEqual(case['corridor_label'], self.record['road'])
        self.assertEqual(case['signal_fingerprint'],
                         f'closure:{CLOSURE_ID}:open')
        self.assertFalse(case['auto_approval_enabled'])
        self.assertEqual(case['external_calls'], 0)
        brief = case['brief']
        self.assertEqual(brief['closure_id'], CLOSURE_ID)
        self.assertEqual(brief['label'], closure_ml.EARLY_ESTIMATE_LABEL)
        self.assertFalse(brief['calibrated'])
        self.assertTrue(brief['early_estimate'])
        self.assertFalse(brief['accuracy_claimed'])
        self.assertTrue(brief['not_yet_ready_for_pilots'])
        self.assertTrue(brief['human_approval_required'])
        self.assertFalse(brief['auto_approval'])
        self.assertEqual(brief['sample_size'], prediction['sample_size'])
        self.assertEqual(brief['prediction']['p50_total_days'],
                         prediction['p50_total_days'])
        self.assertEqual(brief['prediction']['p80_total_days'],
                         prediction['p80_total_days'])
        self.assertEqual(brief['moves'][0]['move_id'],
                         'request_human_approval')
        self.assertNotIn('cost_cents', brief['moves'][0])
        self.assertNotIn('price', brief['moves'][0])
        self.assertEqual(approval['status'], 'pending')
        self.assertEqual(approval['gate'], 'dispatch')
        self.assertEqual(approval['tenant_id'], TENANT_A)
        self.assertEqual(approval['case_id'], case_id)
        self.assertEqual(approval['approver_user_id'], APPROVER_A)
        self.assertTrue(approval['human_decision_required'])
        self.assertFalse(approval['auto_approved'])
        self.assertIsNone(approval['decided_by'])
        self.assertIsNone(approval['decided_at'])
        self.assertEqual(approval['external_calls'], 0)
        self.assertEqual(approval['payload']['label'],
                         closure_ml.EARLY_ESTIMATE_LABEL)
        self.assertFalse(approval['payload']['calibrated'])
        self.assertEqual(approval['payload']['sample_size'],
                         prediction['sample_size'])

        status_a = self.cli_ok(
            'pilot_bridge_admin', 'status', '--closure-id', CLOSURE_ID,
            '--tenant', TENANT_A, '--workflow-db', self.wf_db)
        self.assertTrue(status_a['found'])
        self.assertEqual(status_a['case_count'], 1)
        self.assertEqual(status_a['case_id'], case_id)
        self.assertEqual(status_a['case_status'], 'awaiting_approval')
        self.assertEqual(status_a['approval_id'], approval_id)
        self.assertEqual(status_a['approval_status'], 'pending')
        self.assertEqual(status_a['approval_gate'], 'dispatch')
        self.assertEqual(status_a['label'], closure_ml.EARLY_ESTIMATE_LABEL)
        self.assertFalse(status_a['calibrated'])
        self.assertEqual(status_a['sample_size'], prediction['sample_size'])
        self.assertEqual(status_a['prediction']['p50_total_days'],
                         prediction['p50_total_days'])
        self.assertEqual(len(status_a['cases']), 1)
        self.assertEqual(status_a['cases'][0]['case_id'], case_id)

        # Tenant B sees nothing yet.
        status_b_before = self.cli_ok(
            'pilot_bridge_admin', 'status', '--closure-id', CLOSURE_ID,
            '--tenant', TENANT_B, '--workflow-db', self.wf_db)
        self.assertFalse(status_b_before['found'])
        self.assertEqual(status_b_before['case_count'], 0)
        self.assertEqual(status_b_before['cases'], [])
        approvals_b_before = self.cli_ok(
            'pilot_workflow_admin', 'list-pending-approvals', '--db',
            self.wf_db, '--tenant', TENANT_B)
        self.assertTrue(approvals_b_before['ok'])
        self.assertEqual(approvals_b_before['result']['count'], 0)
        self.assertEqual(approvals_b_before['result']['items'], [])

        # -- 3. workflow_admin approvals list; no auto-approval -------------
        approvals_a = self.cli_ok(
            'pilot_workflow_admin', 'list-pending-approvals', '--db',
            self.wf_db, '--tenant', TENANT_A)
        self.assertTrue(approvals_a['ok'])
        self.assertEqual(approvals_a['command'], 'list-pending-approvals')
        self.assertEqual(approvals_a['tenant_id'], TENANT_A)
        self.assertEqual(approvals_a['external_calls'], 0)
        self.assertFalse(approvals_a['network_used'])
        self.assertFalse(approvals_a['sending_performed'])
        self.assertTrue(approvals_a['not_yet_ready_for_pilots'])
        self.assertTrue(approvals_a['synthetic_only'])
        self.assertEqual(approvals_a['result']['count'], 1)
        pending = approvals_a['result']['items'][0]
        self.assertEqual(pending['approval_id'], approval_id)
        self.assertEqual(pending['case_id'], case_id)
        self.assertEqual(pending['status'], 'pending')
        self.assertEqual(pending['gate'], 'dispatch')
        self.assertEqual(pending['approver_user_id'], APPROVER_A)
        self.assertTrue(pending['human_decision_required'])
        self.assertFalse(pending['auto_approved'])
        self.assertIsNone(pending['decided_by'])
        self.assertIsNone(pending['decided_at'])
        self.assertEqual(pending['payload']['label'],
                         closure_ml.EARLY_ESTIMATE_LABEL)
        self.assertEqual(pending['payload']['sample_size'],
                         prediction['sample_size'])

        # Ungranted user cannot approve even via the explicit CLI; remains
        # pending and timeline has no approval decision before the human step.
        refused = self.cli_err(
            'pilot_workflow_admin', 'approve', '--db', self.wf_db,
            '--tenant', TENANT_A, '--approval-id', approval_id,
            '--approver', 'not-granted-a635', '--reason',
            'Synthetic drill forbidden attempt')
        self.assertEqual(refused['ok'], False)
        self.assertEqual(refused['command'], 'approve')
        self.assertTrue(refused['not_yet_ready_for_pilots'])
        self.assertTrue(refused['synthetic_only'])
        self.assertEqual(refused['error']['code'], 'forbidden')
        still_pending = self.cli_ok(
            'pilot_workflow_admin', 'list-pending-approvals', '--db',
            self.wf_db, '--tenant', TENANT_A)
        self.assertEqual(still_pending['result']['count'], 1)
        self.assertEqual(still_pending['result']['items'][0]['approval_id'],
                         approval_id)
        self.assertEqual(still_pending['result']['items'][0]['status'],
                         'pending')

        # -- 4. idempotent bridge re-sync same case/approval no duplicate ---
        resynced = self.cli_ok(
            'pilot_bridge_admin', 'sync', '--snapshot', self.snapshot,
            '--closure-id', CLOSURE_ID, '--tenant', TENANT_A,
            '--user', OPERATOR_A, '--workflow-db', self.wf_db,
            '--closure-db', self.closure_db)
        self.assertFalse(resynced['created'])
        self.assertFalse(resynced['updated'])
        self.assertFalse(resynced['approval_created'])
        self.assertEqual(resynced['case_id'], case_id)
        self.assertEqual(resynced['approval_id'], approval_id)
        self.assertEqual(resynced['case_status'], 'awaiting_approval')
        self.assertEqual(resynced['approval_status'], 'pending')
        self.assertEqual(resynced['label'],
                         closure_ml.EARLY_ESTIMATE_LABEL)
        self.assertTrue(resynced['closure_ingest']['duplicate_snapshot'])
        status_after_resync = self.cli_ok(
            'pilot_bridge_admin', 'status', '--closure-id', CLOSURE_ID,
            '--tenant', TENANT_A, '--workflow-db', self.wf_db)
        self.assertEqual(status_after_resync['case_count'], 1)
        self.assertEqual(status_after_resync['case_id'], case_id)
        self.assertEqual(status_after_resync['approval_id'], approval_id)
        approvals_after_resync = self.cli_ok(
            'pilot_workflow_admin', 'list-pending-approvals', '--db',
            self.wf_db, '--tenant', TENANT_A)
        self.assertEqual(approvals_after_resync['result']['count'], 1)
        self.assertEqual(
            approvals_after_resync['result']['items'][0]['approval_id'],
            approval_id)

        # -- 5. same closure for tenant B is separate and isolated ----------
        synced_b = self.cli_ok(
            'pilot_bridge_admin', 'sync', '--snapshot', self.snapshot,
            '--closure-id', CLOSURE_ID, '--tenant', TENANT_B,
            '--user', 'operator-b635', '--workflow-db', self.wf_db,
            '--closure-db', self.closure_db)
        self.assertTrue(synced_b['ok'])
        self.assertTrue(synced_b['created'])
        self.assertEqual(synced_b['tenant_id'], TENANT_B)
        self.assertNotEqual(synced_b['case_id'], case_id)
        self.assertNotEqual(synced_b['approval_id'], approval_id)
        self.assertEqual(synced_b['case_status'], 'awaiting_approval')
        self.assertEqual(synced_b['approval_status'], 'pending')
        self.assertEqual(synced_b['label'],
                         closure_ml.EARLY_ESTIMATE_LABEL)
        status_b_after = self.cli_ok(
            'pilot_bridge_admin', 'status', '--closure-id', CLOSURE_ID,
            '--tenant', TENANT_B, '--workflow-db', self.wf_db)
        self.assertTrue(status_b_after['found'])
        self.assertEqual(status_b_after['case_count'], 1)
        self.assertEqual(status_b_after['case_id'], synced_b['case_id'])
        self.assertEqual(status_b_after['approval_id'],
                         synced_b['approval_id'])
        self.assertNotIn(case_id, json.dumps(status_b_after))
        self.assertNotIn(approval_id, json.dumps(status_b_after))
        status_a_again = self.cli_ok(
            'pilot_bridge_admin', 'status', '--closure-id', CLOSURE_ID,
            '--tenant', TENANT_A, '--workflow-db', self.wf_db)
        self.assertEqual(status_a_again['case_id'], case_id)
        self.assertEqual(status_a_again['case_count'], 1)
        self.assertNotIn(synced_b['case_id'], json.dumps(status_a_again))
        self.assertNotIn(synced_b['approval_id'], json.dumps(status_a_again))
        cross_approve = self.cli_err(
            'pilot_workflow_admin', 'approve', '--db', self.wf_db,
            '--tenant', TENANT_B, '--approval-id', approval_id,
            '--approver', APPROVER_A, '--reason',
            'Synthetic cross-tenant attempt')
        self.assertEqual(cross_approve['error']['code'], 'not_found')
        still_pending_a = self.cli_ok(
            'pilot_workflow_admin', 'list-pending-approvals', '--db',
            self.wf_db, '--tenant', TENANT_A)
        self.assertEqual(still_pending_a['result']['count'], 1)
        self.assertEqual(
            still_pending_a['result']['items'][0]['approval_id'],
            approval_id)

        # -- 6. fake chaser outbox entry: shown, queued, nothing sent -------
        thread_id, draft_id, delivery_id = self.seed_fake_outbox(case_id)
        outbox = self.cli_ok(
            'pilot_workflow_admin', 'list-outbox', '--db', self.wf_db,
            '--tenant', TENANT_A, '--actor', VIEWER_A)
        self.assertTrue(outbox['ok'])
        self.assertEqual(outbox['command'], 'list-outbox')
        self.assertTrue(outbox['dry_run'])
        self.assertTrue(outbox['not_yet_ready_for_pilots'])
        self.assertTrue(outbox['synthetic_only'])
        self.assertFalse(outbox['network_used'])
        self.assertFalse(outbox['sending_performed'])
        self.assertEqual(outbox['external_calls'], 0)
        self.assertEqual(outbox['result']['tenant_id'], TENANT_A)
        self.assertEqual(outbox['result']['count'], 1)
        delivery = outbox['result']['items'][0]
        self.assertEqual(delivery['delivery_id'], delivery_id)
        self.assertEqual(delivery['thread_id'], thread_id)
        self.assertEqual(delivery['draft_id'], draft_id)
        self.assertEqual(delivery['status'], 'queued')
        self.assertEqual(delivery['provider'], 'fake')
        self.assertIsNone(delivery['dispatched_at'])
        self.assertEqual(delivery['external_calls'], 0)
        with chaser.PilotWorkflowChaserService(self.wf_db) as service:
            current = service.list_outbox(TENANT_A, VIEWER_A)['items']
            self.assertEqual(len(current), 1)
            self.assertEqual(current[0]['status'], 'queued')
            self.assertIsNone(current[0]['dispatched_at'])
            events = service.list_events(TENANT_A, VIEWER_A)['items']
            self.assertFalse(any(
                e['action'] == 'delivery_dispatched_fake' for e in events))
            settings = service.get_settings(TENANT_A, ADMIN_A)
            self.assertTrue(settings['sending_enabled'])
        outbox_b = self.cli_ok(
            'pilot_workflow_admin', 'list-outbox', '--db', self.wf_db,
            '--tenant', TENANT_B, '--actor', VIEWER_B)
        self.assertEqual(outbox_b['result']['count'], 0)
        self.assertEqual(outbox_b['result']['items'], [])
        self.assertNotIn(delivery_id, json.dumps(outbox_b))

        # -- 7. human approver decides via CLI; gate is now approved --------
        approved = self.cli_ok(
            'pilot_workflow_admin', 'approve', '--db', self.wf_db,
            '--tenant', TENANT_A, '--approval-id', approval_id,
            '--approver', APPROVER_A, '--reason',
            'Synthetic A635 drill human approval')
        self.assertTrue(approved['ok'])
        self.assertEqual(approved['command'], 'approve')
        self.assertEqual(approved['tenant_id'], TENANT_A)
        self.assertEqual(approved['external_calls'], 0)
        self.assertFalse(approved['network_used'])
        self.assertFalse(approved['sending_performed'])
        self.assertTrue(approved['not_yet_ready_for_pilots'])
        self.assertTrue(approved['synthetic_only'])
        decided = approved['result']['approval']
        self.assertEqual(decided['approval_id'], approval_id)
        self.assertEqual(decided['status'], 'approved')
        self.assertEqual(decided['decided_by'], APPROVER_A)
        self.assertEqual(decided['decision_reason'],
                         'Synthetic A635 drill human approval')
        self.assertTrue(decided['human_decision_required'])
        self.assertFalse(decided['auto_approved'])
        self.assertEqual(decided['external_calls'], 0)
        self.assertEqual(decided['payload']['label'],
                         closure_ml.EARLY_ESTIMATE_LABEL)
        self.assertEqual(approved['result']['case']['case_id'], case_id)
        self.assertEqual(approved['result']['case']['status'], 'in_execution')

        pending_after = self.cli_ok(
            'pilot_workflow_admin', 'list-pending-approvals', '--db',
            self.wf_db, '--tenant', TENANT_A)
        self.assertEqual(pending_after['result']['count'], 0)
        self.assertEqual(pending_after['result']['items'], [])
        timeline = self.cli_ok(
            'pilot_workflow_admin', 'show-timeline', '--db', self.wf_db,
            '--tenant', TENANT_A, '--case-id', case_id)
        kinds = [item['kind'] for item in timeline['result']['items']]
        self.assertEqual(kinds, [
            'case_opened', 'brief_recorded', 'approval_requested',
            'approval_approved'])
        self.assertNotIn('approval_rejected', kinds)
        approved_events = [item for item in timeline['result']['items']
                           if item['kind'] == 'approval_approved']
        self.assertEqual(len(approved_events), 1)
        self.assertEqual(approved_events[0]['actor'], APPROVER_A)
        self.assertEqual(approved_events[0]['tenant_id'], TENANT_A)

        status_approved = self.cli_ok(
            'pilot_bridge_admin', 'status', '--closure-id', CLOSURE_ID,
            '--tenant', TENANT_A, '--workflow-db', self.wf_db)
        self.assertTrue(status_approved['found'])
        self.assertEqual(status_approved['case_id'], case_id)
        self.assertEqual(status_approved['approval_id'], approval_id)
        self.assertEqual(status_approved['case_status'], 'in_execution')
        self.assertEqual(status_approved['approval_status'], 'approved')
        self.assertEqual(status_approved['approval']['decided_by'],
                         APPROVER_A)
        self.assertEqual(status_approved['label'],
                         closure_ml.EARLY_ESTIMATE_LABEL)
        self.assertFalse(status_approved['calibrated'])
        self.assertEqual(status_approved['sample_size'],
                         prediction['sample_size'])

        # Tenant B's same-closure case/approval stays pending and isolated.
        status_b_final = self.cli_ok(
            'pilot_bridge_admin', 'status', '--closure-id', CLOSURE_ID,
            '--tenant', TENANT_B, '--workflow-db', self.wf_db)
        self.assertEqual(status_b_final['case_id'], synced_b['case_id'])
        self.assertEqual(status_b_final['case_status'], 'awaiting_approval')
        self.assertEqual(status_b_final['approval_id'],
                         synced_b['approval_id'])
        self.assertEqual(status_b_final['approval_status'], 'pending')
        self.assertIsNone(status_b_final['approval']['decided_by'])
        self.assertNotIn(approval_id, json.dumps(status_b_final))
        approvals_b_final = self.cli_ok(
            'pilot_workflow_admin', 'list-pending-approvals', '--db',
            self.wf_db, '--tenant', TENANT_B)
        self.assertEqual(approvals_b_final['result']['count'], 1)
        self.assertEqual(
            approvals_b_final['result']['items'][0]['approval_id'],
            synced_b['approval_id'])

        # -- 8. closure outcome via existing snapshot-diff mechanism --------
        # Residual noted above: no explicit record-outcome CLI exists; the
        # disappearance-as-reopen ingest scores the previously recorded
        # prediction and calibration reflects that real outcome.
        outcome = self.cli_ok(
            'pilot_closure_admin', 'ingest', '--db', self.closure_db,
            '--source', SOURCE, '--observed-at', self.outcome_at,
            '--snapshot', self.empty_snapshot)
        self.assertEqual(outcome['status'], 'ok')
        self.assertFalse(outcome['duplicate_snapshot'])
        self.assertEqual(outcome['opened'], [])
        self.assertEqual(outcome['updated'], [])
        self.assertEqual(outcome['reopened'], [event_id])
        remaining_open = self.cli_ok(
            'pilot_closure_admin', 'list-open', '--db', self.closure_db)
        self.assertEqual(remaining_open['count'], 0)
        self.assertEqual(remaining_open['items'], [])
        calibration = self.cli_ok(
            'pilot_closure_admin', 'calibration', '--db', self.closure_db)
        self.assertEqual(calibration['status'], 'ok')
        self.assertEqual(calibration['scored_count'], 1)
        expected_ape = round(
            abs(7.0 - recorded['p50_total_days']) / 7.0, 4)
        expected_within = 1 if 7.0 <= recorded['p80_total_days'] else 0
        self.assertEqual(calibration['median_abs_pct_error'], expected_ape)
        self.assertEqual(calibration['p80_coverage'], float(expected_within))
        self.assertEqual(calibration['label'],
                         closure_ml.EARLY_ESTIMATE_LABEL)
        self.assertFalse(calibration['calibrated'])
        self.assertEqual(calibration['event_counts'],
                         {'open': 0, 'reopened': 1})
        self.assertEqual(calibration['prediction_counts'],
                         {'total': 1, 'scored': 1, 'unscored': 0})
        self.assertEqual(calibration['predictor_sample_sizes'], {
            group: len(closure_ml.SEED_DURATIONS_DAYS[group])
            for group in closure_ml.GROUPS})

    def test_cli_errors_are_fixed_secret_free_json_without_side_effects(self):
        missing_snapshot = str(
            self.root / ('missing-' + SECRET_MARKER + '.json'))
        # closure_admin: fixed error object, no path/secret echo.
        closure_err = self.cli_err(
            'pilot_closure_admin', 'ingest', '--db', self.closure_db,
            '--source', SOURCE, '--observed-at', self.observed_at,
            '--snapshot', missing_snapshot)
        self.assertEqual(closure_err,
                         {'error': 'Snapshot file is unavailable.'})
        self.assertFalse(Path(self.closure_db).exists())
        self.assertEqual(self.cli_err(
            'pilot_closure_admin', 'predict', '--cause', ''),
            {'error': 'Cause is required.'})
        self.assertEqual(self.cli_err(
            'pilot_closure_admin', 'record-prediction', '--db',
            self.closure_db, '--event-id', '0'),
            {'error': 'Event id must be a positive integer.'})
        self.assertEqual(self.cli_err(
            'pilot_closure_admin', 'unknown-' + SECRET_MARKER),
            {'error': 'Invalid arguments'})

        # bridge_admin: fixed structured error, no store creation on input
        # validation failure, no secret snapshot text echoed.
        bridge_err = self.cli_err(
            'pilot_bridge_admin', 'sync', '--snapshot', missing_snapshot,
            '--closure-id', CLOSURE_ID, '--tenant', TENANT_A,
            '--user', OPERATOR_A, '--workflow-db', self.wf_db,
            '--closure-db', self.closure_db)
        self.assertEqual(bridge_err, {
            'ok': False,
            'command': 'sync',
            'error': {'code': 'snapshot_unavailable',
                      'message': 'Snapshot file is unavailable.'},
            'not_yet_ready_for_pilots': True,
            'synthetic_only': True,
            'external_calls': 0,
        })
        bad_id = self.cli_err(
            'pilot_bridge_admin', 'sync', '--snapshot', self.snapshot,
            '--closure-id', 'bad id ' + SECRET_MARKER,
            '--tenant', TENANT_A, '--user', OPERATOR_A,
            '--workflow-db', self.wf_db, '--closure-db', self.closure_db)
        self.assertEqual(bad_id['error'], {
            'code': 'invalid_closure_id',
            'message': 'Closure id is invalid.'})
        secret_snapshot = self.write_json('secret-snapshot.json', {
            'source': SOURCE,
            'observed_at': self.observed_at,
            'records': [{**self.record,
                         'road': 'Synthetic token=' + SECRET_MARKER}],
        })
        secret_err = self.cli_err(
            'pilot_bridge_admin', 'sync', '--snapshot', secret_snapshot,
            '--closure-id', CLOSURE_ID, '--tenant', TENANT_A,
            '--user', OPERATOR_A, '--workflow-db', self.wf_db,
            '--closure-db', self.closure_db)
        self.assertEqual(secret_err['error'], {
            'code': 'secret_rejected',
            'message': 'Closure text must not contain secrets.'})
        self.assertFalse(Path(self.wf_db).exists())
        self.assertFalse(Path(self.closure_db).exists())
        bad_command = self.cli_err(
            'pilot_bridge_admin', 'unknown-' + SECRET_MARKER)
        self.assertEqual(bad_command['error'], {
            'code': 'invalid_arguments', 'message': 'Invalid arguments'})
        self.assertEqual(bad_command['command'], None)
        self.assertTrue(bad_command['not_yet_ready_for_pilots'])
        self.assertTrue(bad_command['synthetic_only'])
        self.assertEqual(bad_command['external_calls'], 0)

        # workflow_admin: fixed structured errors, no secret/path echo.
        error_db = str(self.root / 'error-workflow.sqlite3')
        wf_err = self.cli_err(
            'pilot_workflow_admin', 'list-cases', '--db', error_db,
            '--tenant', TENANT_A, '--unexpected', SECRET_MARKER)
        self.assertEqual(wf_err, {
            'ok': False,
            'command': None,
            'not_yet_ready_for_pilots': True,
            'synthetic_only': True,
            'error': {'code': 'invalid_arguments',
                      'message': 'invalid command arguments'},
        })
        self.assertFalse(Path(error_db).exists())
        missing_approver = self.cli_err(
            'pilot_workflow_admin', 'approve', '--db', error_db,
            '--tenant', TENANT_A, '--approval-id',
            'apr_' + '0' * 24)
        self.assertEqual(missing_approver['error'], {
            'code': 'invalid_arguments',
            'message': 'invalid command arguments'})
        self.assertFalse(Path(error_db).exists())
        secret_tenant = self.cli_err(
            'pilot_workflow_admin', 'list-outbox', '--db', error_db,
            '--tenant', 'sk-' + SECRET_MARKER, '--actor', VIEWER_A)
        self.assertEqual(secret_tenant['error']['code'], 'secret_rejected')
        self.assertNotIn(SECRET_MARKER, secret_tenant['error']['message'])


if __name__ == '__main__':
    unittest.main()

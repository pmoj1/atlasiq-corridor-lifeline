"""A632 pilot bridge operator CLI tests (synthetic temp data only).

Synthetic temp SQLite/JSON data under SSD TMPDIR only; no real accounts,
customers, secrets, provider/LLM calls, deployment, network, live polling,
scheduler or email. **NOT YET READY FOR PILOTS** retained.
"""
import ast
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from corridor_lifeline import closure_ml
from corridor_lifeline import pilot_workflow as wf
from corridor_lifeline import pilot_bridge_admin as admin_mod
from corridor_lifeline.closure_ml import (
    EARLY_ESTIMATE_LABEL,
    GROUPS,
    SEED_DURATIONS_DAYS,
)
from corridor_lifeline.pilot_bridge_admin import main

T0 = '2026-12-24T00:00:00+00:00'
T1 = '2026-12-24T00:05:00+00:00'
T2 = '2026-12-24T00:02:00+00:00'
TENANT_A = 'ten_a632_alpha'
TENANT_B = 'ten_a632_bravo'
CLOSURE_ID = 'syn-a632-alpha'
CLOSURE_ID_B = 'syn-a632-bravo'
SECRET = 'SYNTHETIC-A632-SECRET-9f3a'
SOURCE = 'synthetic-a632-feed'
REC = {
    'closure_id': CLOSURE_ID,
    'road': 'Synthetic A632 Highway',
    'segment': 'Synthetic A632 Flood Segment',
    'cause': 'Cyclone flooding',
    'restriction_type': 'Closed',
    'source_url': 'https://synthetic.invalid/a632/feed',
}
REC_B = {
    **REC,
    'closure_id': CLOSURE_ID_B,
    'segment': 'Synthetic A632 Bravo Segment',
    'cause': 'Bushfire',
}
FORBIDDEN_ATTRS = {
    'approve', 'reject', 'decide_approval', 'approve_approval',
    'reject_approval', 'resolve_case', 'close_case', 'stand_down',
    'dispatch', 'dispatch_fake_outbox', 'spend', 'send', 'send_email',
    'execute', '_db', '_write', '_read', '_lock',
}


class PilotBridgeAdminTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a632-')
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.wf_db = str(self.root / 'workflow.sqlite3')
        self.closure_db = str(self.root / 'closure.sqlite3')

    def write_json(self, name, payload):
        path = self.root / name
        path.write_text(json.dumps(payload), encoding='utf-8')
        return str(path)

    def write_snapshot(self, records=None, *, name='snapshot.json',
                       source=SOURCE, observed_at=T0, wrap=True):
        if records is None:
            records = [REC]
        payload = ({'source': source, 'observed_at': observed_at,
                    'records': records} if wrap else records)
        return self.write_json(name, payload)

    def run_cli(self, *args):
        out = io.StringIO()
        err = io.StringIO()
        code = main(list(args), stdout=out, stderr=err)
        return code, out.getvalue(), err.getvalue()

    def assert_ok(self, *args):
        code, out, err = self.run_cli(*args)
        self.assertEqual(code, 0, (out, err))
        self.assertEqual(err, '')
        self.assertTrue(out.endswith('\n'))
        self.assertEqual(out.count('\n'), 1)
        payload = json.loads(out)
        self.assertIsInstance(payload, dict)
        return payload

    def assert_cli_error(self, args, code, message, *, secret=None,
                         command=None):
        rc, out, err = self.run_cli(*args)
        self.assertEqual(rc, 2, (out, err))
        self.assertEqual(out, '')
        self.assertTrue(err.endswith('\n'))
        self.assertEqual(err.count('\n'), 1)
        payload = json.loads(err)
        self.assertEqual(payload, {
            'ok': False,
            'command': command,
            'error': {'code': code, 'message': message},
            'not_yet_ready_for_pilots': True,
            'synthetic_only': True,
            'external_calls': 0,
        })
        for text in (out, err):
            self.assertNotIn('Traceback', text)
            self.assertNotIn('File "', text)
            self.assertNotIn('sqlite3', text)
            self.assertNotIn('usage:', text)
            if secret is not None:
                self.assertNotIn(secret, text)
        return payload

    def sync_args(self, *extra, closure_id=CLOSURE_ID, tenant=TENANT_A,
                  user='operator1', snapshot=None, workflow_db=None,
                  closure_db=None, source=None, observed_at=None):
        argv = [
            'sync',
            '--snapshot', snapshot or str(self.root / 'snapshot.json'),
            '--closure-id', closure_id,
            '--tenant', tenant,
            '--user', user,
            '--workflow-db', workflow_db or self.wf_db,
            '--closure-db', closure_db or self.closure_db,
        ]
        if source is not None:
            argv.extend(['--source', source])
        if observed_at is not None:
            argv.extend(['--observed-at', observed_at])
        argv.extend(extra)
        return argv

    def status_args(self, *, closure_id=CLOSURE_ID, tenant=TENANT_A,
                    workflow_db=None, closure_db=None, extra=()):
        argv = [
            'status',
            '--closure-id', closure_id,
            '--tenant', tenant,
            '--workflow-db', workflow_db or self.wf_db,
        ]
        if closure_db is not None:
            argv.extend(['--closure-db', closure_db])
        argv.extend(extra)
        return argv

    def timeline_kinds(self, store, tenant, case_id):
        return [item['kind'] for item in
                store.list_timeline(tenant, case_id)['items']]

    def test_sync_creates_pending_case_with_prediction_labels_preserved(self):
        self.write_snapshot()
        payload = self.assert_ok(*self.sync_args('--at', T0))

        self.assertTrue(payload['ok'])
        self.assertEqual(payload['status'], 'ok')
        self.assertEqual(payload['command'], 'sync')
        self.assertTrue(payload['synthetic_only'])
        self.assertTrue(payload['not_yet_ready_for_pilots'])
        self.assertFalse(payload['network_used'])
        self.assertEqual(payload['external_calls'], 0)
        self.assertEqual(payload['tenant_id'], TENANT_A)
        self.assertEqual(payload['closure_id'], CLOSURE_ID)
        self.assertEqual(payload['closure_status'], 'open')
        self.assertEqual(payload['closure_phase'], 'open')
        self.assertTrue(payload['created'])
        self.assertTrue(payload['updated'])
        self.assertTrue(payload['approval_created'])
        self.assertEqual(payload['voided_approvals'], [])
        self.assertEqual(payload['approval_gate'], 'dispatch')
        self.assertEqual(payload['label'], EARLY_ESTIMATE_LABEL)
        self.assertEqual(payload['label'], 'early_estimate_not_calibrated')
        self.assertFalse(payload['calibrated'])
        self.assertEqual(payload['sample_size'],
                         len(SEED_DURATIONS_DAYS['flood_cyclone']))
        self.assertGreater(payload['sample_size'], 0)
        self.assertEqual(payload['cause_group'], 'flood_cyclone')
        self.assertTrue(payload['human_approval_required'])
        self.assertFalse(payload['auto_approval'])

        case_id = payload['case_id']
        approval_id = payload['approval_id']
        self.assertIsInstance(case_id, str)
        self.assertTrue(case_id)
        self.assertIsInstance(approval_id, str)
        self.assertTrue(approval_id)
        self.assertEqual(payload['case_status'], 'awaiting_approval')
        self.assertEqual(payload['case_state'], 'awaiting_approval')
        self.assertEqual(payload['approval_status'], 'pending')
        self.assertEqual(payload['approval_state'], 'pending')

        prediction = payload['prediction']
        self.assertEqual(prediction['label'], EARLY_ESTIMATE_LABEL)
        self.assertFalse(prediction['calibrated'])
        self.assertEqual(prediction['sample_size'],
                         payload['sample_size'])
        self.assertEqual(prediction['cause_group'], 'flood_cyclone')
        self.assertGreater(prediction['p50_total_days'], 0)
        self.assertGreaterEqual(prediction['p80_total_days'],
                                prediction['p50_total_days'])
        self.assertIn('p50_remaining_days', prediction)
        self.assertIn('p80_remaining_days', prediction)

        ingest = payload['closure_ingest']
        self.assertFalse(ingest['duplicate_snapshot'])
        self.assertEqual(len(ingest['opened']), 1)
        self.assertEqual(ingest['updated'], [])
        self.assertEqual(ingest['reopened'], [])
        conn = sqlite3.connect(self.closure_db)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                'SELECT * FROM closure_events WHERE id=?',
                (ingest['opened'][0],)).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row['status'], 'open')
            self.assertEqual(row['road'], REC['road'])
            self.assertEqual(row['segment'], REC['segment'])
            self.assertEqual(row['cause_group'], 'flood_cyclone')
        finally:
            conn.close()

        with wf.PilotWorkflowStore(self.wf_db) as store:
            case = store.get_case(TENANT_A, case_id)
            approval = store.get_approval(TENANT_A, approval_id)
            self.assertEqual(case, payload['case'])
            self.assertEqual(approval, payload['approval'])
            self.assertEqual(case['tenant_id'], TENANT_A)
            self.assertEqual(case['status'], 'awaiting_approval')
            self.assertEqual(case['site_label'], REC['segment'])
            self.assertEqual(case['corridor_label'], REC['road'])
            self.assertEqual(case['signal_fingerprint'],
                             f'closure:{CLOSURE_ID}:open')
            self.assertFalse(case['auto_approval_enabled'])
            self.assertEqual(case['external_calls'], 0)
            self.assertIsNone(case['selected_move_id'])

            brief = case['brief']
            self.assertEqual(brief['closure_id'], CLOSURE_ID)
            self.assertEqual(brief['closure_status'], 'open')
            self.assertEqual(brief['closure_phase'], 'open')
            self.assertEqual(brief['road'], REC['road'])
            self.assertEqual(brief['segment'], REC['segment'])
            self.assertEqual(brief['cause'], REC['cause'])
            self.assertEqual(brief['restriction_type'],
                             REC['restriction_type'])
            self.assertEqual(brief['label'], EARLY_ESTIMATE_LABEL)
            self.assertFalse(brief['calibrated'])
            self.assertTrue(brief['early_estimate'])
            self.assertFalse(brief['accuracy_claimed'])
            self.assertTrue(brief['not_yet_ready_for_pilots'])
            self.assertTrue(brief['human_approval_required'])
            self.assertFalse(brief['auto_approval'])
            self.assertEqual(brief['sample_size'], prediction['sample_size'])
            self.assertEqual(brief['cause_group'], 'flood_cyclone')
            self.assertEqual(brief['prediction']['label'],
                             EARLY_ESTIMATE_LABEL)
            self.assertFalse(brief['prediction']['calibrated'])
            self.assertEqual(brief['prediction']['sample_size'],
                             prediction['sample_size'])
            self.assertEqual(brief['prediction']['cause_group'],
                             'flood_cyclone')
            self.assertEqual(brief['prediction']['p50_total_days'],
                             prediction['p50_total_days'])
            self.assertEqual(brief['prediction']['p80_total_days'],
                             prediction['p80_total_days'])
            self.assertEqual(brief['prediction']['p50_remaining_days'],
                             prediction['p50_remaining_days'])
            self.assertEqual(brief['prediction']['p80_remaining_days'],
                             prediction['p80_remaining_days'])
            self.assertEqual(brief['prediction']['elapsed_days'],
                             prediction['elapsed_days'])
            self.assertEqual(len(brief['moves']), 1)
            move = brief['moves'][0]
            self.assertEqual(move['move_id'], 'request_human_approval')
            self.assertTrue(move['requires_human_approval'])
            self.assertNotIn('cost_cents', move)
            self.assertNotIn('price', move)
            self.assertEqual(brief['approval_request'], {
                'gate': 'dispatch', 'amount_cents': None,
                'currency': 'AUD'})

            self.assertEqual(approval['status'], 'pending')
            self.assertEqual(approval['gate'], 'dispatch')
            self.assertIsNone(approval['amount_cents'])
            self.assertEqual(approval['currency'], 'AUD')
            self.assertEqual(approval['tenant_id'], TENANT_A)
            self.assertEqual(approval['case_id'], case_id)
            self.assertEqual(approval['requested_by'], 'operator1')
            self.assertTrue(approval['human_decision_required'])
            self.assertFalse(approval['auto_approved'])
            self.assertIsNone(approval['decided_by'])
            self.assertIsNone(approval['decided_at'])
            self.assertEqual(approval['external_calls'], 0)
            self.assertEqual(approval['payload']['label'],
                             EARLY_ESTIMATE_LABEL)
            self.assertFalse(approval['payload']['calibrated'])
            self.assertEqual(approval['payload']['sample_size'],
                             prediction['sample_size'])

            kinds = self.timeline_kinds(store, TENANT_A, case_id)
            self.assertEqual(kinds, [
                'case_opened', 'brief_recorded', 'approval_requested'])
            self.assertNotIn('approval_approved', kinds)
            self.assertNotIn('approval_rejected', kinds)
            self.assertEqual(store.list_cases(TENANT_A)['count'], 1)
            self.assertEqual(
                store.list_approvals(TENANT_A, case_id=case_id)['count'], 1)

    def test_rerun_is_idempotent_and_changed_prediction_reuses_case(self):
        self.write_snapshot()
        first = self.assert_ok(*self.sync_args('--at', T0))
        second = self.assert_ok(*self.sync_args('--at', T1))
        self.assertTrue(first['created'])
        self.assertFalse(second['created'])
        self.assertFalse(second['updated'])
        self.assertFalse(second['approval_created'])
        self.assertEqual(second['case_id'], first['case_id'])
        self.assertEqual(second['approval_id'], first['approval_id'])
        self.assertEqual(second['case_status'], 'awaiting_approval')
        self.assertEqual(second['approval_status'], 'pending')
        self.assertEqual(second['voided_approvals'], [])
        self.assertTrue(second['closure_ingest']['duplicate_snapshot'])
        self.assertEqual(second['label'], EARLY_ESTIMATE_LABEL)
        self.assertFalse(second['calibrated'])
        self.assertEqual(second['sample_size'], first['sample_size'])

        with wf.PilotWorkflowStore(self.wf_db) as store:
            case_id = first['case_id']
            self.assertEqual(store.list_cases(TENANT_A)['count'], 1)
            self.assertEqual(
                store.list_approvals(TENANT_A, case_id=case_id)['count'], 1)
            self.assertEqual(self.timeline_kinds(store, TENANT_A, case_id), [
                'case_opened', 'brief_recorded', 'approval_requested'])

        changed = self.assert_ok(
            *self.sync_args('--elapsed-days', '2', '--at', T1))
        self.assertFalse(changed['created'])
        self.assertTrue(changed['updated'])
        self.assertTrue(changed['approval_created'])
        self.assertEqual(changed['case_id'], first['case_id'])
        self.assertNotEqual(changed['approval_id'], first['approval_id'])
        self.assertEqual(changed['voided_approvals'],
                         [first['approval_id']])
        self.assertEqual(changed['case_status'], 'awaiting_approval')
        self.assertEqual(changed['approval_status'], 'pending')
        self.assertEqual(changed['label'], EARLY_ESTIMATE_LABEL)
        self.assertFalse(changed['calibrated'])
        self.assertEqual(changed['case']['brief']['prediction']['elapsed_days'],
                         2.0)
        self.assertEqual(changed['case']['brief']['label'],
                         EARLY_ESTIMATE_LABEL)
        self.assertFalse(changed['case']['brief']['calibrated'])
        self.assertNotEqual(changed['approval_id'], first['approval_id'])

        with wf.PilotWorkflowStore(self.wf_db) as store:
            case_id = first['case_id']
            self.assertEqual(store.list_cases(TENANT_A)['count'], 1)
            self.assertEqual(
                store.list_approvals(TENANT_A, case_id=case_id)['count'], 2)
            old = store.get_approval(TENANT_A, first['approval_id'])
            new = store.get_approval(TENANT_A, changed['approval_id'])
            self.assertEqual(old['status'], 'voided')
            self.assertEqual(new['status'], 'pending')
            self.assertFalse(new['auto_approved'])
            self.assertIsNone(new['decided_by'])
            pending = store.list_approvals(
                TENANT_A, case_id=case_id, status='pending')
            self.assertEqual(pending['count'], 1)
            self.assertEqual(pending['items'][0]['approval_id'],
                             changed['approval_id'])
            kinds = self.timeline_kinds(store, TENANT_A, case_id)
            self.assertEqual(kinds.count('case_opened'), 1)
            self.assertEqual(kinds.count('brief_recorded'), 2)
            self.assertEqual(kinds.count('approval_voided'), 1)
            self.assertEqual(kinds.count('approval_requested'), 2)
            self.assertNotIn('approval_approved', kinds)
            self.assertNotIn('approval_rejected', kinds)

        rerun = self.assert_ok(
            *self.sync_args('--elapsed-days', '2', '--at', T1))
        self.assertFalse(rerun['created'])
        self.assertFalse(rerun['updated'])
        self.assertFalse(rerun['approval_created'])
        self.assertEqual(rerun['case_id'], first['case_id'])
        self.assertEqual(rerun['approval_id'], changed['approval_id'])
        with wf.PilotWorkflowStore(self.wf_db) as store:
            self.assertEqual(store.list_cases(TENANT_A)['count'], 1)
            self.assertEqual(
                store.list_approvals(
                    TENANT_A, case_id=first['case_id'])['count'], 2)
            self.assertEqual(
                self.timeline_kinds(store, TENANT_A, first['case_id']),
                kinds)

    def test_tenant_isolation_and_read_only_status(self):
        self.write_snapshot()
        result_a = self.assert_ok(
            *self.sync_args('--at', T0, tenant=TENANT_A, user='operator1'))
        result_b = self.assert_ok(
            *self.sync_args('--at', T0, tenant=TENANT_B, user='operator2'))
        self.assertTrue(result_a['created'])
        self.assertTrue(result_b['created'])
        self.assertEqual(result_a['closure_id'], result_b['closure_id'])
        self.assertNotEqual(result_a['case_id'], result_b['case_id'])
        self.assertNotEqual(result_a['approval_id'], result_b['approval_id'])
        self.assertEqual(result_a['case']['signal_fingerprint'],
                         result_b['case']['signal_fingerprint'])
        self.assertEqual(result_a['case']['site_id'],
                         result_b['case']['site_id'])

        missing_closure_db = str(self.root / 'status-untouched.sqlite3')
        status_a = self.assert_ok(*self.status_args(
            closure_db=missing_closure_db))
        status_b = self.assert_ok(*self.status_args(
            tenant=TENANT_B, closure_db=missing_closure_db))
        self.assertFalse(Path(missing_closure_db).exists())
        for status, own, other in (
                (status_a, result_a, result_b),
                (status_b, result_b, result_a)):
            self.assertTrue(status['ok'])
            self.assertEqual(status['command'], 'status')
            self.assertTrue(status['found'])
            self.assertEqual(status['tenant_id'], own['tenant_id'])
            self.assertEqual(status['closure_id'], CLOSURE_ID)
            self.assertEqual(status['case_count'], 1)
            self.assertEqual(len(status['cases']), 1)
            self.assertEqual(status['case_id'], own['case_id'])
            self.assertEqual(status['case_status'], 'awaiting_approval')
            self.assertEqual(status['case_state'], 'awaiting_approval')
            self.assertEqual(status['approval_id'], own['approval_id'])
            self.assertEqual(status['approval_status'], 'pending')
            self.assertEqual(status['approval_state'], 'pending')
            self.assertEqual(status['approval_gate'], 'dispatch')
            self.assertEqual(status['label'], EARLY_ESTIMATE_LABEL)
            self.assertFalse(status['calibrated'])
            self.assertEqual(status['sample_size'], own['sample_size'])
            self.assertEqual(status['cause_group'], 'flood_cyclone')
            self.assertEqual(status['prediction']['label'],
                             EARLY_ESTIMATE_LABEL)
            self.assertFalse(status['prediction']['calibrated'])
            self.assertEqual(status['prediction']['sample_size'],
                             own['sample_size'])
            self.assertTrue(status['human_approval_required'])
            self.assertFalse(status['auto_approval'])
            self.assertTrue(status['not_yet_ready_for_pilots'])
            self.assertNotIn(other['case_id'], json.dumps(status))
            self.assertNotIn(other['approval_id'], json.dumps(status))

        status_reopened_phase = self.assert_ok(*self.status_args(
            extra=('--phase', 'reopened')))
        self.assertFalse(status_reopened_phase['found'])
        self.assertEqual(status_reopened_phase['case_count'], 0)
        self.assertIsNone(status_reopened_phase['case_id'])
        status_missing = self.assert_ok(
            *self.status_args(tenant='ten_a632_missing'))
        self.assertFalse(status_missing['found'])
        self.assertEqual(status_missing['case_count'], 0)
        self.assertEqual(status_missing['cases'], [])
        self.assertIsNone(status_missing['label'])
        missing_wf_db = str(self.root / 'never-created.sqlite3')
        status_no_db = self.assert_ok(*self.status_args(
            tenant='ten_a632_missing', workflow_db=missing_wf_db))
        self.assertFalse(status_no_db['found'])
        self.assertFalse(Path(missing_wf_db).exists())

        with wf.PilotWorkflowStore(self.wf_db) as store:
            self.assertEqual(store.list_cases(TENANT_A)['count'], 1)
            self.assertEqual(store.list_cases(TENANT_B)['count'], 1)
            self.assertEqual(
                store.list_approvals(TENANT_A)['count'], 1)
            self.assertEqual(
                store.list_approvals(TENANT_B)['count'], 1)
            self.assertIsNone(store.get_case(TENANT_A, result_b['case_id']))
            self.assertIsNone(store.get_case(TENANT_B, result_a['case_id']))
            self.assertIsNone(store.get_approval(
                TENANT_A, result_b['approval_id']))
            self.assertIsNone(store.get_approval(
                TENANT_B, result_a['approval_id']))
            with self.assertRaises(wf.WorkflowNotFoundError):
                store.list_timeline(TENANT_A, result_b['case_id'])
            with self.assertRaises(wf.WorkflowNotFoundError):
                store.list_timeline(TENANT_B, result_a['case_id'])
            b_case_before = store.get_case(TENANT_B, result_b['case_id'])
            b_kinds_before = self.timeline_kinds(
                store, TENANT_B, result_b['case_id'])

        rerun_a = self.assert_ok(
            *self.sync_args('--at', T1, tenant=TENANT_A, user='operator1'))
        self.assertFalse(rerun_a['created'])
        self.assertFalse(rerun_a['updated'])
        self.assertFalse(rerun_a['approval_created'])
        self.assertEqual(rerun_a['case_id'], result_a['case_id'])
        self.assertEqual(rerun_a['approval_id'], result_a['approval_id'])
        with wf.PilotWorkflowStore(self.wf_db) as store:
            self.assertEqual(store.list_cases(TENANT_A)['count'], 1)
            self.assertEqual(store.list_cases(TENANT_B)['count'], 1)
            self.assertEqual(store.get_case(TENANT_B, result_b['case_id']),
                             b_case_before)
            self.assertEqual(
                self.timeline_kinds(store, TENANT_B, result_b['case_id']),
                b_kinds_before)
            self.assertEqual(
                self.timeline_kinds(store, TENANT_A, result_a['case_id']),
                ['case_opened', 'brief_recorded', 'approval_requested'])

    def test_status_handles_reopened_closure_as_new_case(self):
        self.write_snapshot()
        opened = self.assert_ok(*self.sync_args('--at', T0))
        self.assertEqual(opened['closure_status'], 'open')
        reopened_snapshot = self.write_snapshot(
            [{**REC, 'status': 'reopened', 'first_seen_open_at': T2}],
            name='snapshot-reopened.json', observed_at=T2)
        reopened = self.assert_ok(*self.sync_args(
            '--at', T2, snapshot=reopened_snapshot, observed_at=T2))
        self.assertEqual(reopened['closure_status'], 'reopened')
        self.assertEqual(reopened['closure_phase'], 'reopened')
        self.assertTrue(reopened['created'])
        self.assertTrue(reopened['updated'])
        self.assertNotEqual(reopened['case_id'], opened['case_id'])
        self.assertNotEqual(reopened['approval_id'], opened['approval_id'])
        self.assertEqual(reopened['case_status'], 'awaiting_approval')
        self.assertEqual(reopened['approval_status'], 'pending')
        self.assertIn('new workflow case',
                      reopened['reopened_closure_policy'])
        self.assertEqual(
            reopened['case']['brief']['closure_status'], 'reopened')
        self.assertEqual(reopened['case']['brief']['first_seen_open_at'], T2)

        rerun = self.assert_ok(*self.sync_args(
            '--at', T2, snapshot=reopened_snapshot, observed_at=T2))
        self.assertFalse(rerun['created'])
        self.assertFalse(rerun['updated'])
        self.assertEqual(rerun['case_id'], reopened['case_id'])
        self.assertEqual(rerun['approval_id'], reopened['approval_id'])

        status_all = self.assert_ok(*self.status_args())
        self.assertTrue(status_all['found'])
        self.assertEqual(status_all['case_count'], 2)
        self.assertEqual(status_all['case_id'], reopened['case_id'])
        self.assertEqual(status_all['closure_phase'], 'reopened')
        self.assertEqual(status_all['case_status'], 'awaiting_approval')
        self.assertEqual(status_all['approval_status'], 'pending')
        self.assertEqual(status_all['label'], EARLY_ESTIMATE_LABEL)
        self.assertFalse(status_all['calibrated'])
        phases = {item['closure_phase']: item
                  for item in status_all['cases']}
        self.assertEqual(set(phases), {'open', 'reopened'})
        self.assertEqual(phases['open']['case_id'], opened['case_id'])
        self.assertEqual(phases['reopened']['case_id'], reopened['case_id'])

        status_open = self.assert_ok(*self.status_args(
            extra=('--phase', 'open')))
        self.assertTrue(status_open['found'])
        self.assertEqual(status_open['case_count'], 1)
        self.assertEqual(status_open['case_id'], opened['case_id'])
        self.assertEqual(status_open['closure_phase'], 'open')
        status_reopened = self.assert_ok(*self.status_args(
            extra=('--phase', 'reopened')))
        self.assertTrue(status_reopened['found'])
        self.assertEqual(status_reopened['case_count'], 1)
        self.assertEqual(status_reopened['case_id'], reopened['case_id'])
        self.assertEqual(status_reopened['closure_phase'], 'reopened')
        with wf.PilotWorkflowStore(self.wf_db) as store:
            self.assertEqual(store.list_cases(TENANT_A)['count'], 2)
            for case_id in (opened['case_id'], reopened['case_id']):
                kinds = self.timeline_kinds(store, TENANT_A, case_id)
                self.assertEqual(kinds, [
                    'case_opened', 'brief_recorded', 'approval_requested'])
            self.assertEqual(
                store.get_approval(TENANT_A, opened['approval_id'])['status'],
                'pending')
            self.assertEqual(
                store.get_approval(
                    TENANT_A, reopened['approval_id'])['status'], 'pending')

    def test_cli_never_auto_approves_even_with_grants_and_settings(self):
        self.write_snapshot()
        with wf.PilotWorkflowStore(self.wf_db) as store:
            store.update_settings(
                TENANT_A, actor='admin1', at=T0,
                allow_self_approve_below_threshold=True)
            for gate in wf.GATES:
                for user_id in ('boss1', 'operator1'):
                    store.grant_approver(
                        TENANT_A, user_id=user_id, gate=gate,
                        limit_cents=5_000_000, actor='admin1', at=T0)
            self.assertEqual(len(store.list_grants(TENANT_A)['items']),
                             len(wf.GATES) * 2)
            settings = store.get_settings(TENANT_A)
            self.assertTrue(settings['allow_self_approve_below_threshold'])

        result = self.assert_ok(
            *self.sync_args('--at', T0, tenant=TENANT_A, user='operator1'))
        approval = result['approval']
        self.assertEqual(result['case_status'], 'awaiting_approval')
        self.assertEqual(result['approval_gate'], 'dispatch')
        self.assertEqual(result['approval_status'], 'pending')
        self.assertEqual(result['label'], EARLY_ESTIMATE_LABEL)
        self.assertFalse(result['calibrated'])
        self.assertTrue(result['human_approval_required'])
        self.assertFalse(result['auto_approval'])
        self.assertEqual(approval['status'], 'pending')
        self.assertEqual(approval['gate'], 'dispatch')
        self.assertIn(approval['approver_user_id'], ('boss1', 'operator1'))
        self.assertTrue(approval['human_decision_required'])
        self.assertFalse(approval['auto_approved'])
        self.assertIsNone(approval['decided_by'])
        self.assertIsNone(approval['decided_at'])

        spend_snapshot = self.write_snapshot(
            [REC_B], name='snapshot-bravo.json')
        spend = self.assert_ok(*self.sync_args(
            '--gate', 'spend', '--amount-cents', '12345', '--at', T0,
            snapshot=spend_snapshot, closure_id=CLOSURE_ID_B))
        self.assertEqual(spend['closure_id'], CLOSURE_ID_B)
        self.assertNotEqual(spend['case_id'], result['case_id'])
        self.assertEqual(spend['case_status'], 'awaiting_approval')
        self.assertEqual(spend['approval_gate'], 'spend')
        self.assertEqual(spend['approval_status'], 'pending')
        self.assertFalse(spend['auto_approval'])
        self.assertEqual(spend['approval']['status'], 'pending')
        self.assertEqual(spend['approval']['gate'], 'spend')
        self.assertEqual(spend['approval']['amount_cents'], 12345)
        self.assertEqual(spend['approval']['currency'], 'AUD')
        self.assertIsNone(spend['approval']['decided_by'])
        self.assertIsNone(spend['approval']['decided_at'])
        self.assertFalse(spend['approval']['auto_approved'])
        self.assertTrue(spend['approval']['human_decision_required'])
        self.assertEqual(
            spend['case']['brief']['approval_request'],
            {'gate': 'spend', 'amount_cents': 12345, 'currency': 'AUD'})
        self.assertNotIn('cost_cents', spend['case']['brief']['moves'][0])
        self.assertNotIn('price', spend['case']['brief']['moves'][0])
        self.assertEqual(spend['label'], EARLY_ESTIMATE_LABEL)
        self.assertEqual(spend['cause_group'], 'bushfire')
        self.assertFalse(spend['calibrated'])
        self.assertEqual(spend['sample_size'],
                         len(SEED_DURATIONS_DAYS['bushfire']))

        with wf.PilotWorkflowStore(self.wf_db) as store:
            self.assertEqual(store.list_cases(TENANT_A)['count'], 2)
            self.assertEqual(
                store.list_approvals(TENANT_A, status='pending')['count'], 2)
            self.assertEqual(
                store.list_approvals(TENANT_A, status='approved')['count'], 0)
            self.assertEqual(
                store.list_approvals(TENANT_A, status='rejected')['count'], 0)
            self.assertEqual(
                store.list_approvals(TENANT_A, status='voided')['count'], 0)
            for payload, case_id in (
                    (result, result['case_id']),
                    (spend, spend['case_id'])):
                kinds = self.timeline_kinds(store, TENANT_A, case_id)
                self.assertEqual(kinds, [
                    'case_opened', 'brief_recorded', 'approval_requested'])
                self.assertNotIn('approval_approved', kinds)
                self.assertNotIn('approval_rejected', kinds)
                case = store.get_case(TENANT_A, case_id)
                self.assertEqual(case['status'], 'awaiting_approval')
                self.assertFalse(case['auto_approval_enabled'])
                approval = store.get_approval(
                    TENANT_A, payload['approval_id'])
                self.assertEqual(approval['status'], 'pending')
                self.assertIsNone(approval['decided_by'])
                self.assertIsNone(approval['decided_at'])
                self.assertFalse(approval['auto_approved'])

        # Static boundary check: the CLI references only public read/bridge
        # methods and imports no network/process/scheduler modules.
        source = Path(admin_mod.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        attrs = {
            node.attr for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
        }
        self.assertTrue(FORBIDDEN_ATTRS.isdisjoint(attrs),
                        FORBIDDEN_ATTRS & attrs)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0]
                                for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imported.add(node.module.split('.')[0])
                else:
                    imported.update(alias.name.split('.')[0]
                                    for alias in node.names)
        for banned in ('socket', 'urllib', 'http', 'requests', 'smtplib',
                       'subprocess', 'threading', 'asyncio', 'multiprocessing',
                       'os', 'time', 'server', 'cloud_server',
                       'mining_server'):
            self.assertNotIn(banned, imported)
        self.assertIn('pilot_workflow', imported)
        self.assertIn('pilot_closure_workflow_bridge', imported)
        self.assertIn('closure_ml', imported)

    def test_fixed_secret_free_errors_on_bad_input(self):
        self.write_snapshot()
        secret = SECRET
        snapshot = str(self.root / 'snapshot.json')

        self.assert_cli_error([], 'invalid_arguments', 'Invalid arguments',
                              secret=secret)
        self.assert_cli_error(['bogus-command', '--token', secret],
                              'invalid_arguments', 'Invalid arguments',
                              secret=secret)
        self.assert_cli_error(
            ['sync', '--snapshot', snapshot, '--tenant', TENANT_A],
            'invalid_arguments', 'Invalid arguments', secret=secret)

        self.assert_cli_error(
            self.sync_args(closure_id='bad id ' + secret),
            'invalid_closure_id', 'Closure id is invalid.', secret=secret,
            command='sync')
        self.assert_cli_error(
            self.sync_args(tenant='bad tenant ' + secret),
            'invalid_request', 'Tenant id is invalid.', secret=secret,
            command='sync')
        self.assert_cli_error(
            self.sync_args(user='   '),
            'invalid_input', 'User is required.', secret=secret,
            command='sync')
        self.assert_cli_error(
            self.sync_args('--elapsed-days', 'nan'),
            'invalid_input',
            'Elapsed days must be a non-negative finite number.',
            secret=secret, command='sync')
        self.assert_cli_error(
            self.sync_args('--elapsed-days', '-1'),
            'invalid_input',
            'Elapsed days must be a non-negative finite number.',
            secret=secret, command='sync')
        self.assert_cli_error(
            self.sync_args('--runway-hours', 'inf'),
            'invalid_input',
            'Runway hours must be a non-negative finite number.',
            secret=secret, command='sync')
        self.assert_cli_error(
            self.sync_args('--at', 'bad-time-' + secret),
            'invalid_input',
            'Workflow time must be an ISO-8601 timestamp.',
            secret=secret, command='sync')
        self.assert_cli_error(
            self.sync_args('--at', '2026-12-24T00:00:00'),
            'invalid_input',
            'Workflow time must include a timezone offset.',
            secret=secret, command='sync')

        missing_path = str(self.root / ('missing-' + secret + '.json'))
        self.assert_cli_error(
            self.sync_args(snapshot=missing_path),
            'snapshot_unavailable', 'Snapshot file is unavailable.',
            secret=secret, command='sync')
        bad_json = self.root / 'bad.json'
        bad_json.write_text('{"records": [' + secret, encoding='utf-8')
        self.assert_cli_error(
            self.sync_args(snapshot=str(bad_json)),
            'snapshot_invalid_json', 'Snapshot file is not valid JSON.',
            secret=secret, command='sync')
        bad_utf8 = self.root / 'bad-utf8.json'
        bad_utf8.write_bytes(b'\xff' + secret.encode('utf-8'))
        self.assert_cli_error(
            self.sync_args(snapshot=str(bad_utf8)),
            'snapshot_invalid_utf8',
            'Snapshot file is not valid UTF-8 JSON.',
            secret=secret, command='sync')
        wrong_shape = self.write_json('wrong-shape.json',
                                      {'records': secret})
        self.assert_cli_error(
            self.sync_args(snapshot=wrong_shape),
            'snapshot_invalid_shape',
            'Snapshot must be a JSON list of record objects or an object '
            'with a records list.', secret=secret, command='sync')
        wrong_record = self.write_json('wrong-record.json', [1, secret])
        self.assert_cli_error(
            self.sync_args(snapshot=wrong_record),
            'snapshot_invalid_shape',
            'Snapshot must be a JSON list of record objects or an object '
            'with a records list.', secret=secret, command='sync')
        self.assert_cli_error(
            self.sync_args('--source', 'token=' + secret),
            'snapshot_source_invalid', 'Snapshot source is invalid.',
            secret=secret, command='sync')
        self.assert_cli_error(
            self.sync_args('--observed-at', 'not-a-time-' + secret),
            'invalid_input',
            'Observed time must be an ISO-8601 timestamp.',
            secret=secret, command='sync')
        self.assert_cli_error(
            self.sync_args('--observed-at', '2026-12-24T00:00:00'),
            'invalid_input',
            'Observed time must include a timezone offset.',
            secret=secret, command='sync')
        self.assert_cli_error(
            self.sync_args(closure_id='unknown-closure'),
            'closure_not_found',
            'Closure id was not found in snapshot.',
            secret=secret, command='sync')

        bad_closure = self.write_snapshot(
            [{**REC, 'road': '   '}], name='bad-closure.json')
        self.assert_cli_error(
            self.sync_args(snapshot=bad_closure),
            'invalid_closure',
            'Closure record must include road and segment labels.',
            secret=secret, command='sync')
        closed_closure = self.write_snapshot(
            [{**REC, 'status': 'closed'}], name='closed-closure.json')
        self.assert_cli_error(
            self.sync_args(snapshot=closed_closure),
            'invalid_closure',
            'Closure record must have open or reopened status.',
            secret=secret, command='sync')
        secret_closure = self.write_snapshot(
            [{**REC, 'road': 'Synthetic token=' + secret}],
            name='secret-closure.json')
        self.assert_cli_error(
            self.sync_args(snapshot=secret_closure),
            'secret_rejected',
            'Closure text must not contain secrets.',
            secret=secret, command='sync')
        self.assert_cli_error(
            self.sync_args('--gate', 'other'),
            'invalid_request', 'Approval gate is invalid.',
            secret=secret, command='sync')
        self.assert_cli_error(
            self.sync_args('--gate', 'spend'),
            'invalid_request',
            'Spend approval requires an explicit amount_cents.',
            secret=secret, command='sync')
        self.assert_cli_error(
            self.sync_args('--amount-cents', '0'),
            'invalid_request', 'Approval amount_cents is invalid.',
            secret=secret, command='sync')
        self.assert_cli_error(
            self.sync_args('--currency', 'aud'),
            'invalid_request', 'Approval currency is invalid.',
            secret=secret, command='sync')
        self.assert_cli_error(
            self.sync_args('--severity', 'extreme'),
            'invalid_request', 'Workflow severity is invalid.',
            secret=secret, command='sync')
        self.assert_cli_error(
            self.sync_args('--requested-by', 'system'),
            'invalid_request',
            'Approval requester must be a human user.',
            secret=secret, command='sync')

        blocker = self.root / 'blocker'
        blocker.write_text('synthetic blocker', encoding='utf-8')
        bad_closure_db = str(blocker / 'closure.sqlite3')
        self.assert_cli_error(
            self.sync_args(closure_db=bad_closure_db),
            'closure_db_unavailable', 'Closure database is unavailable.',
            secret=secret, command='sync')
        bad_wf_db = str(blocker / 'workflow.sqlite3')
        ok_closure_db = str(self.root / 'closure-ok.sqlite3')
        self.assert_cli_error(
            self.sync_args(workflow_db=bad_wf_db, closure_db=ok_closure_db),
            'storage_unavailable', 'Workflow storage is unavailable.',
            secret=secret, command='sync')
        self.assertTrue(Path(ok_closure_db).exists())

        # Read-only validation errors never leave cases or closure rows.
        self.assertFalse(Path(self.wf_db).exists())
        self.assertFalse(Path(self.closure_db).exists())
        with wf.PilotWorkflowStore(self.wf_db) as store:
            self.assertEqual(store.list_cases(TENANT_A)['count'], 0)
            self.assertEqual(store.list_cases(TENANT_B)['count'], 0)

        self.assert_cli_error(
            ['status', '--closure-id', CLOSURE_ID, '--tenant', TENANT_A],
            'invalid_arguments', 'Invalid arguments', secret=secret)
        self.assert_cli_error(
            self.status_args(closure_id='bad id ' + secret),
            'invalid_closure_id', 'Closure id is invalid.', secret=secret,
            command='status')
        self.assert_cli_error(
            self.status_args(tenant='bad tenant ' + secret),
            'invalid_request', 'Tenant id is invalid.', secret=secret,
            command='status')
        self.assert_cli_error(
            self.status_args(extra=('--phase', 'bad-' + secret)),
            'invalid_arguments', 'Invalid arguments', secret=secret)
        bad_wf_dir = self.root / 'workflow-dir'
        bad_wf_dir.mkdir()
        self.assert_cli_error(
            self.status_args(workflow_db=str(bad_wf_dir)),
            'storage_unavailable', 'Workflow storage is unavailable.',
            secret=secret, command='status')

    def test_module_entrypoint_emits_single_json_object(self):
        repo_root = Path(__file__).resolve().parent.parent
        env = os.environ.copy()
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        env['TMPDIR'] = str(self.root)
        env['OPENAI_API_KEY'] = ''
        env['OPENAI_MODEL'] = ''
        missing_db = str(self.root / 'entrypoint-missing.sqlite3')
        proc = subprocess.run(
            [sys.executable, '-m', 'corridor_lifeline.pilot_bridge_admin',
             'status', '--closure-id', CLOSURE_ID, '--tenant', TENANT_A,
             '--workflow-db', missing_db],
            cwd=str(repo_root), capture_output=True, text=True, env=env,
            timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr, '')
        self.assertEqual(proc.stdout.count('\n'), 1)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload['command'], 'status')
        self.assertTrue(payload['ok'])
        self.assertFalse(payload['found'])
        self.assertTrue(payload['not_yet_ready_for_pilots'])
        self.assertFalse(Path(missing_db).exists())

        bad = subprocess.run(
            [sys.executable, '-m', 'corridor_lifeline.pilot_bridge_admin',
             'not-a-command'],
            cwd=str(repo_root), capture_output=True, text=True, env=env,
            timeout=30)
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(bad.stdout, '')
        self.assertEqual(bad.stderr.count('\n'), 1)
        error = json.loads(bad.stderr)
        self.assertEqual(error['error'], {
            'code': 'invalid_arguments', 'message': 'Invalid arguments'})
        self.assertNotIn('Traceback', bad.stderr)
        self.assertNotIn('usage:', bad.stderr)
        self.assertNotIn('sqlite3', bad.stderr)


if __name__ == '__main__':
    unittest.main()

"""A630 synthetic tests for the pilot closure-to-workflow bridge backend.

Synthetic temp SQLite/JSON-style closure rows only; injected timestamps; no
real accounts, customers, suppliers, authorities, prices, permits or secrets,
no network, email, sending, dispatch, spending, provider/LLM call, scheduler
or deployment. **NOT YET READY FOR PILOTS** retained.
"""
import ast
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest

from corridor_lifeline import closure_ml
from corridor_lifeline import pilot_workflow as wf
from corridor_lifeline import pilot_closure_workflow_bridge as bridge_mod
from corridor_lifeline.closure_ml import ClosureDurationPredictor, ClosureLogger

T0 = '2026-12-24T00:00:00+00:00'
T1 = '2026-12-24T00:05:00+00:00'
T2 = '2026-12-24T00:02:00+00:00'
TENANT_A = 'ten_a630_alpha'
TENANT_B = 'ten_a630_bravo'
SECRET_MARKER = 'SYNTHETIC-A630-SECRET-9f3a'
REC = {
    'road': 'Synthetic A630 Highway',
    'segment': 'Synthetic A630 Flood Segment',
    'cause': 'Cyclone flooding',
    'restriction_type': 'Closed',
    'source_url': 'https://synthetic.invalid/a630/feed',
}
FORBIDDEN_STORE_ATTRS = {
    'approve', 'reject', 'decide_approval', 'resolve_case', 'reject_case',
    'close_case', 'stand_down', 'mark_monitoring', 'dispatch_fake_outbox',
    '_db', '_write', '_read', '_lock', '_require_case',
}


class PilotClosureWorkflowBridgeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a630-')
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.wf_db = str(self.root / 'workflow.sqlite3')

    def make_closure(self, *, rec=None, name='closure.sqlite3'):
        """Build a synthetic open closure row through closure_ml ingest."""
        path = str(self.root / name)
        logger = ClosureLogger(path)
        try:
            result = logger.ingest_snapshot(
                'synthetic-a630-feed', T0, [dict(rec or REC)])
            self.assertEqual(len(result['opened']), 1)
            event_id = result['opened'][0]
            row = logger.db.execute(
                'SELECT * FROM closure_events WHERE id=?',
                (event_id,)).fetchone()
            self.assertIsNotNone(row)
            return dict(row)
        finally:
            logger.db.close()

    def flood_prediction(self, *, durations=None):
        predictor = ClosureDurationPredictor(durations)
        prediction = predictor.predict('flood_cyclone')
        self.assertEqual(prediction['label'],
                         closure_ml.EARLY_ESTIMATE_LABEL)
        self.assertFalse(prediction['calibrated'])
        return prediction

    def updated_flood_prediction(self):
        durations = {
            group: list(values)
            for group, values in closure_ml.SEED_DURATIONS_DAYS.items()
        }
        durations['flood_cyclone'].append(45.0)
        prediction = self.flood_prediction(durations=durations)
        self.assertNotEqual(
            prediction['p50_total_days'],
            self.flood_prediction()['p50_total_days'])
        return prediction

    def timeline_kinds(self, store, tenant, case_id):
        return [item['kind'] for item in
                store.list_timeline(tenant, case_id)['items']]

    def test_creates_case_from_synthetic_flood_closure_with_labels(self):
        closure = self.make_closure()
        prediction = self.flood_prediction()
        self.assertEqual(closure['status'], 'open')
        self.assertEqual(closure['cause_group'], 'flood_cyclone')
        self.assertGreater(prediction['sample_size'], 0)

        with wf.PilotWorkflowStore(self.wf_db) as store:
            bridge = bridge_mod.ClosureWorkflowBridge(store)
            result = bridge.sync_case(
                TENANT_A, closure, prediction, actor='operator1', at=T0)

            self.assertEqual(result['status'], 'ok')
            self.assertEqual(result['tenant_id'], TENANT_A)
            self.assertEqual(result['closure_id'], str(closure['id']))
            self.assertEqual(result['closure_status'], 'open')
            self.assertEqual(result['closure_phase'], 'open')
            self.assertEqual(result['label'],
                             closure_ml.EARLY_ESTIMATE_LABEL)
            self.assertEqual(result['label'],
                             'early_estimate_not_calibrated')
            self.assertFalse(result['calibrated'])
            self.assertEqual(result['sample_size'],
                             prediction['sample_size'])
            self.assertEqual(result['cause_group'], 'flood_cyclone')
            self.assertTrue(result['created'])
            self.assertTrue(result['updated'])
            self.assertTrue(result['approval_created'])
            self.assertTrue(result['human_approval_required'])
            self.assertFalse(result['auto_approval'])
            self.assertEqual(result['external_calls'], 0)
            self.assertTrue(result['not_yet_ready_for_pilots'])
            self.assertIn('new workflow case',
                          result['reopened_closure_policy'])

            case = result['case']
            self.assertEqual(case['tenant_id'], TENANT_A)
            self.assertEqual(case['status'], 'awaiting_approval')
            self.assertEqual(case['site_label'], REC['segment'])
            self.assertEqual(case['corridor_label'], REC['road'])
            self.assertFalse(case['auto_approval_enabled'])
            self.assertEqual(case['external_calls'], 0)
            self.assertIsNone(case['selected_move_id'])
            brief = case['brief']
            self.assertEqual(brief['closure_id'], str(closure['id']))
            self.assertEqual(brief['closure_status'], 'open')
            self.assertEqual(brief['closure_phase'], 'open')
            self.assertEqual(brief['road'], REC['road'])
            self.assertEqual(brief['segment'], REC['segment'])
            self.assertEqual(brief['cause'], REC['cause'])
            self.assertEqual(brief['restriction_type'],
                             REC['restriction_type'])
            self.assertEqual(brief['label'],
                             closure_ml.EARLY_ESTIMATE_LABEL)
            self.assertFalse(brief['calibrated'])
            self.assertTrue(brief['early_estimate'])
            self.assertFalse(brief['accuracy_claimed'])
            self.assertTrue(brief['not_yet_ready_for_pilots'])
            self.assertTrue(brief['human_approval_required'])
            self.assertFalse(brief['auto_approval'])
            self.assertEqual(brief['sample_size'],
                             prediction['sample_size'])
            self.assertEqual(brief['cause_group'], 'flood_cyclone')
            pred = brief['prediction']
            self.assertEqual(pred['label'],
                             closure_ml.EARLY_ESTIMATE_LABEL)
            self.assertFalse(pred['calibrated'])
            self.assertEqual(pred['sample_size'],
                             prediction['sample_size'])
            self.assertEqual(pred['cause_group'], 'flood_cyclone')
            self.assertEqual(pred['p50_total_days'],
                             prediction['p50_total_days'])
            self.assertEqual(pred['p80_total_days'],
                             prediction['p80_total_days'])
            self.assertEqual(pred['p50_remaining_days'],
                             prediction['p50_remaining_days'])
            self.assertEqual(pred['p80_remaining_days'],
                             prediction['p80_remaining_days'])
            self.assertEqual(pred['elapsed_days'],
                             prediction['elapsed_days'])
            self.assertEqual(len(brief['moves']), 1)
            move = brief['moves'][0]
            self.assertEqual(move['move_id'], 'request_human_approval')
            self.assertTrue(move['requires_human_approval'])
            # No invented price: the placeholder move carries no cost.
            self.assertNotIn('cost_cents', move)
            self.assertNotIn('price', move)
            self.assertEqual(brief['approval_request'], {
                'gate': 'dispatch', 'amount_cents': None,
                'currency': 'AUD'})

            approval = result['approval']
            self.assertEqual(approval['status'], 'pending')
            self.assertEqual(approval['gate'], 'dispatch')
            self.assertEqual(approval['tenant_id'], TENANT_A)
            self.assertEqual(approval['case_id'], case['case_id'])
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

            kinds = self.timeline_kinds(
                store, TENANT_A, case['case_id'])
            self.assertEqual(kinds, [
                'case_opened', 'brief_recorded', 'approval_requested'])
            self.assertNotIn('approval_approved', kinds)
            self.assertNotIn('approval_rejected', kinds)
            self.assertEqual(store.get_case(TENANT_A, case['case_id']),
                             case)
            self.assertEqual(
                store.get_approval(TENANT_A, approval['approval_id']),
                approval)

    def test_idempotent_rerun_and_prediction_update_without_duplication(self):
        closure = self.make_closure()
        prediction = self.flood_prediction()
        with wf.PilotWorkflowStore(self.wf_db) as store:
            bridge = bridge_mod.ClosureWorkflowBridge(store)
            first = bridge.sync_case(
                TENANT_A, closure, prediction, actor='operator1', at=T0)
            second = bridge.sync_case(
                TENANT_A, closure, prediction, actor='operator1', at=T1)
            self.assertTrue(first['created'])
            self.assertTrue(first['updated'])
            self.assertFalse(second['created'])
            self.assertFalse(second['updated'])
            self.assertFalse(second['approval_created'])
            self.assertEqual(second['case_id'], first['case_id'])
            self.assertEqual(second['approval_id'], first['approval_id'])
            self.assertEqual(second['voided_approvals'], [])
            self.assertEqual(store.list_cases(TENANT_A)['count'], 1)
            self.assertEqual(
                store.list_approvals(TENANT_A, case_id=first['case_id'])
                ['count'], 1)
            self.assertEqual(
                self.timeline_kinds(store, TENANT_A, first['case_id']),
                ['case_opened', 'brief_recorded', 'approval_requested'])

        # Reopen the same temp SQLite store: persistence keeps idempotency.
        with wf.PilotWorkflowStore(self.wf_db) as store:
            bridge = bridge_mod.ClosureWorkflowBridge(store)
            third = bridge.sync_case(
                TENANT_A, closure, prediction, actor='operator1', at=T1)
            self.assertFalse(third['created'])
            self.assertFalse(third['updated'])
            self.assertFalse(third['approval_created'])
            self.assertEqual(third['case_id'], first['case_id'])
            self.assertEqual(third['approval_id'], first['approval_id'])
            self.assertEqual(store.list_cases(TENANT_A)['count'], 1)
            self.assertEqual(
                self.timeline_kinds(store, TENANT_A, first['case_id']),
                ['case_opened', 'brief_recorded', 'approval_requested'])

            changed_prediction = self.updated_flood_prediction()
            changed = bridge.sync_case(
                TENANT_A, closure, changed_prediction, actor='operator1',
                at=T1)
            self.assertFalse(changed['created'])
            self.assertTrue(changed['updated'])
            self.assertTrue(changed['approval_created'])
            self.assertEqual(changed['case_id'], first['case_id'])
            self.assertNotEqual(changed['approval_id'], first['approval_id'])
            self.assertEqual(changed['voided_approvals'],
                             [first['approval_id']])
            self.assertEqual(
                changed['case']['brief']['prediction']['p50_total_days'],
                changed_prediction['p50_total_days'])
            self.assertEqual(
                changed['case']['brief']['label'],
                closure_ml.EARLY_ESTIMATE_LABEL)
            self.assertFalse(
                changed['case']['brief']['calibrated'])
            self.assertEqual(changed['case']['status'], 'awaiting_approval')
            self.assertEqual(store.get_case(TENANT_A, first['case_id']),
                             changed['case'])
            old_approval = store.get_approval(
                TENANT_A, first['approval_id'])
            self.assertEqual(old_approval['status'], 'voided')
            self.assertEqual(changed['approval']['status'], 'pending')
            self.assertFalse(changed['approval']['auto_approved'])
            pending = store.list_approvals(
                TENANT_A, case_id=first['case_id'], status='pending')
            self.assertEqual(pending['count'], 1)
            self.assertEqual(pending['items'][0]['approval_id'],
                             changed['approval_id'])
            self.assertEqual(store.list_cases(TENANT_A)['count'], 1)
            kinds = self.timeline_kinds(store, TENANT_A, first['case_id'])
            self.assertEqual(kinds.count('brief_recorded'), 2)
            self.assertEqual(kinds.count('approval_voided'), 1)
            self.assertEqual(kinds.count('approval_requested'), 2)
            self.assertNotIn('approval_approved', kinds)

            rerun = bridge.sync_case(
                TENANT_A, closure, changed_prediction, actor='operator1',
                at=T1)
            self.assertFalse(rerun['created'])
            self.assertFalse(rerun['updated'])
            self.assertFalse(rerun['approval_created'])
            self.assertEqual(rerun['approval_id'], changed['approval_id'])
            self.assertEqual(store.list_cases(TENANT_A)['count'], 1)
            self.assertEqual(
                store.list_approvals(
                    TENANT_A, case_id=first['case_id'])['count'], 2)
            self.assertEqual(
                self.timeline_kinds(store, TENANT_A, first['case_id']),
                kinds)

    def test_tenant_isolation_same_closure_and_rerun_no_crosstalk(self):
        closure = self.make_closure()
        prediction = self.flood_prediction()
        with wf.PilotWorkflowStore(self.wf_db) as store:
            bridge = bridge_mod.ClosureWorkflowBridge(store)
            result_a = bridge.sync_case(
                TENANT_A, closure, prediction, actor='operator1', at=T0)
            result_b = bridge_mod.sync_closure_case(
                store, TENANT_B, closure, prediction, actor='operator2',
                at=T0)
            self.assertTrue(result_a['created'])
            self.assertTrue(result_b['created'])
            self.assertEqual(result_a['closure_id'], result_b['closure_id'])
            self.assertNotEqual(result_a['case_id'], result_b['case_id'])
            self.assertNotEqual(result_a['approval_id'],
                                result_b['approval_id'])
            self.assertEqual(
                result_a['case']['signal_fingerprint'],
                result_b['case']['signal_fingerprint'])
            self.assertEqual(
                result_a['case']['site_id'], result_b['case']['site_id'])

            self.assertEqual(
                store.get_case(TENANT_A, result_a['case_id']),
                result_a['case'])
            self.assertEqual(
                store.get_case(TENANT_B, result_b['case_id']),
                result_b['case'])
            self.assertIsNone(store.get_case(TENANT_A, result_b['case_id']))
            self.assertIsNone(store.get_case(TENANT_B, result_a['case_id']))
            self.assertEqual(store.list_cases(TENANT_A)['count'], 1)
            self.assertEqual(store.list_cases(TENANT_B)['count'], 1)
            self.assertEqual(
                store.list_cases(TENANT_A)['items'][0]['case_id'],
                result_a['case_id'])
            self.assertEqual(
                store.list_cases(TENANT_B)['items'][0]['case_id'],
                result_b['case_id'])
            self.assertEqual(
                store.list_approvals(TENANT_A)['count'], 1)
            self.assertEqual(
                store.list_approvals(TENANT_B)['count'], 1)
            self.assertIsNone(
                store.get_approval(TENANT_A, result_b['approval_id']))
            self.assertIsNone(
                store.get_approval(TENANT_B, result_a['approval_id']))
            with self.assertRaises(wf.WorkflowNotFoundError):
                store.list_timeline(TENANT_A, result_b['case_id'])
            with self.assertRaises(wf.WorkflowNotFoundError):
                store.list_timeline(TENANT_B, result_a['case_id'])

            b_case_before = store.get_case(TENANT_B, result_b['case_id'])
            b_kinds_before = self.timeline_kinds(
                store, TENANT_B, result_b['case_id'])
            b_approval_before = store.get_approval(
                TENANT_B, result_b['approval_id'])
            rerun_a = bridge.sync_case(
                TENANT_A, closure, prediction, actor='operator1', at=T1)
            self.assertFalse(rerun_a['created'])
            self.assertFalse(rerun_a['updated'])
            self.assertFalse(rerun_a['approval_created'])
            self.assertEqual(rerun_a['case_id'], result_a['case_id'])
            self.assertEqual(rerun_a['approval_id'],
                             result_a['approval_id'])
            self.assertEqual(store.get_case(TENANT_B, result_b['case_id']),
                             b_case_before)
            self.assertEqual(
                self.timeline_kinds(store, TENANT_B, result_b['case_id']),
                b_kinds_before)
            self.assertEqual(
                store.get_approval(TENANT_B, result_b['approval_id']),
                b_approval_before)
            self.assertEqual(store.list_cases(TENANT_A)['count'], 1)
            self.assertEqual(store.list_cases(TENANT_B)['count'], 1)

    def test_reopened_closure_creates_new_case_and_is_idempotent(self):
        closure = self.make_closure()
        reopened = {
            **closure,
            'status': 'reopened',
            'first_seen_open_at': T2,
        }
        prediction = self.flood_prediction()
        with wf.PilotWorkflowStore(self.wf_db) as store:
            bridge = bridge_mod.ClosureWorkflowBridge(store)
            opened = bridge.sync_case(
                TENANT_A, closure, prediction, actor='operator1', at=T0)
            reopen_result = bridge.sync_case(
                TENANT_A, reopened, prediction, actor='operator1', at=T2)
            self.assertTrue(reopen_result['created'])
            self.assertTrue(reopen_result['updated'])
            self.assertEqual(reopen_result['closure_status'], 'reopened')
            self.assertEqual(reopen_result['closure_phase'], 'reopened')
            self.assertEqual(reopen_result['closure_id'],
                             opened['closure_id'])
            self.assertNotEqual(reopen_result['case_id'], opened['case_id'])
            self.assertNotEqual(reopen_result['approval_id'],
                                opened['approval_id'])
            self.assertEqual(reopen_result['case']['status'],
                             'awaiting_approval')
            self.assertEqual(
                reopen_result['case']['brief']['closure_status'], 'reopened')
            self.assertEqual(
                reopen_result['case']['brief']['closure_phase'], 'reopened')
            self.assertEqual(
                reopen_result['case']['brief']['first_seen_open_at'], T2)
            self.assertEqual(
                reopen_result['case']['brief']['label'],
                closure_ml.EARLY_ESTIMATE_LABEL)
            self.assertFalse(
                reopen_result['case']['brief']['calibrated'])
            self.assertEqual(store.list_cases(TENANT_A)['count'], 2)
            self.assertEqual(store.get_case(TENANT_A, opened['case_id']),
                             opened['case'])
            self.assertEqual(
                store.get_case(TENANT_A, reopen_result['case_id']),
                reopen_result['case'])
            self.assertNotEqual(
                reopened['status'], closure['status'])

            reopen_rerun = bridge.sync_case(
                TENANT_A, reopened, prediction, actor='operator1', at=T2)
            self.assertFalse(reopen_rerun['created'])
            self.assertFalse(reopen_rerun['updated'])
            self.assertFalse(reopen_rerun['approval_created'])
            self.assertEqual(reopen_rerun['case_id'],
                             reopen_result['case_id'])
            self.assertEqual(reopen_rerun['approval_id'],
                             reopen_result['approval_id'])
            self.assertEqual(store.list_cases(TENANT_A)['count'], 2)
            self.assertEqual(
                store.get_approval(TENANT_A, opened['approval_id'])['status'],
                'pending')
            self.assertEqual(
                store.get_approval(
                    TENANT_A, reopen_result['approval_id'])['status'],
                'pending')
            self.assertEqual(
                self.timeline_kinds(store, TENANT_A, opened['case_id']),
                ['case_opened', 'brief_recorded', 'approval_requested'])
            self.assertEqual(
                self.timeline_kinds(store, TENANT_A, reopen_result['case_id']),
                ['case_opened', 'brief_recorded', 'approval_requested'])

    def test_never_auto_approves_even_with_grants_and_only_public_api(self):
        closure = self.make_closure()
        prediction = self.flood_prediction()
        with wf.PilotWorkflowStore(self.wf_db) as store:
            store.update_settings(
                TENANT_A, actor='admin1', at=T0,
                allow_self_approve_below_threshold=True)
            for gate in wf.GATES:
                store.grant_approver(
                    TENANT_A, user_id='boss1', gate=gate,
                    limit_cents=2_000_000, actor='admin1', at=T0)
                store.grant_approver(
                    TENANT_A, user_id='operator1', gate=gate,
                    limit_cents=2_000_000, actor='admin1', at=T0)
            bridge = bridge_mod.ClosureWorkflowBridge(store)
            result = bridge.sync_case(
                TENANT_A, closure, prediction, actor='operator1', at=T0)
            approval = result['approval']
            case = store.get_case(TENANT_A, result['case_id'])
            self.assertEqual(result['case']['status'], 'awaiting_approval')
            self.assertEqual(case['status'], 'awaiting_approval')
            self.assertFalse(case['auto_approval_enabled'])
            self.assertEqual(approval['status'], 'pending')
            self.assertEqual(approval['gate'], 'dispatch')
            self.assertEqual(approval['approver_user_id'], 'boss1')
            self.assertTrue(approval['human_decision_required'])
            self.assertFalse(approval['auto_approved'])
            self.assertIsNone(approval['decided_by'])
            self.assertIsNone(approval['decided_at'])
            self.assertFalse(result['auto_approval'])
            kinds = self.timeline_kinds(store, TENANT_A, result['case_id'])
            self.assertEqual(kinds, [
                'case_opened', 'brief_recorded', 'approval_requested'])
            self.assertNotIn('approval_approved', kinds)
            self.assertNotIn('approval_rejected', kinds)
            self.assertEqual(
                store.list_approvals(
                    TENANT_A, case_id=result['case_id'], status='pending')
                ['count'], 1)
            self.assertEqual(
                store.list_approvals(
                    TENANT_A, case_id=result['case_id'], status='approved')
                ['count'], 0)

            # Explicit caller-supplied spend amount is passed through only;
            # bridge invents no price and still leaves it pending approval.
            closure_b = self.make_closure(name='closure-b.sqlite3')
            for gate in wf.GATES:
                store.grant_approver(
                    TENANT_B, user_id='boss2', gate=gate,
                    limit_cents=2_000_000, actor='admin2', at=T0)
            spend = bridge.sync_case(
                TENANT_B, closure_b, prediction, actor='operator2',
                requested_by='operator2', gate='spend',
                amount_cents=12345, at=T0)
            self.assertEqual(spend['approval']['status'], 'pending')
            self.assertEqual(spend['approval']['gate'], 'spend')
            self.assertEqual(spend['approval']['amount_cents'], 12345)
            self.assertEqual(spend['approval']['currency'], 'AUD')
            self.assertEqual(
                spend['case']['brief']['approval_request']['amount_cents'],
                12345)
            self.assertNotIn('cost_cents', spend['case']['brief']['moves'][0])
            self.assertIsNone(spend['approval']['decided_by'])
            self.assertFalse(spend['approval']['auto_approved'])
            self.assertEqual(spend['case']['status'], 'awaiting_approval')
            self.assertNotIn(
                'approval_approved',
                self.timeline_kinds(store, TENANT_B, spend['case_id']))

        # Static check: the bridge uses only public PilotWorkflowStore API
        # methods and imports no network/sending/process modules.
        source = Path(bridge_mod.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        attrs = {
            node.attr for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
        }
        self.assertTrue(FORBIDDEN_STORE_ATTRS.isdisjoint(attrs),
                        FORBIDDEN_STORE_ATTRS & attrs)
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
                       'subprocess', 'os', 'threading', 'server',
                       'cloud_server', 'mining_server'):
            self.assertNotIn(banned, imported)
        self.assertIn('pilot_workflow', imported)
        self.assertIn('closure_ml', imported)

    def assert_bridge_error(self, call, code, message, *,
                            secret=None, store=None, tenant=None):
        with self.assertRaises(bridge_mod.BridgeError) as ctx:
            call()
        exc = ctx.exception
        self.assertEqual(exc.code, code)
        self.assertEqual(exc.message, message)
        self.assertEqual(str(exc), message)
        for text in (str(exc), repr(exc), exc.message):
            self.assertNotIn('Traceback', text)
            self.assertNotIn('sqlite', text)
            self.assertNotIn('File "', text)
            if secret is not None:
                self.assertNotIn(secret, text)
        if store is not None and tenant is not None:
            self.assertEqual(store.list_cases(tenant)['count'], 0)
        return exc

    def test_fixed_secret_free_errors_and_validation_boundaries(self):
        closure = self.make_closure()
        prediction = self.flood_prediction()
        with wf.PilotWorkflowStore(self.wf_db) as store:
            bridge = bridge_mod.ClosureWorkflowBridge(store)
            base = dict(actor='operator1', at=T0)

            self.assert_bridge_error(
                lambda: bridge_mod.ClosureWorkflowBridge(None),
                'invalid_store', 'A PilotWorkflowStore instance is required.')
            self.assert_bridge_error(
                lambda: bridge_mod.ClosureWorkflowBridge(object()),
                'invalid_store', 'A PilotWorkflowStore instance is required.')
            self.assert_bridge_error(
                lambda: bridge.sync_case(TENANT_A, [], prediction, **base),
                'invalid_closure',
                'Closure record must be a mapping with an open status.',
                store=store, tenant=TENANT_A)
            self.assert_bridge_error(
                lambda: bridge.sync_case(
                    TENANT_A, {**closure, 'status': 'closed'}, prediction,
                    **base),
                'invalid_closure',
                'Closure record must have open or reopened status.',
                store=store, tenant=TENANT_A)
            for bad_id in (None, 0, -3, True, 'bad id', 'x' * 65):
                bad_closure = {**closure, 'id': bad_id}
                bad_closure.pop('closure_id', None)
                self.assert_bridge_error(
                    lambda c=bad_closure: bridge.sync_case(
                        TENANT_A, c, prediction, **base),
                    'invalid_closure', 'Closure id is invalid.',
                    store=store, tenant=TENANT_A)
            self.assert_bridge_error(
                lambda: bridge.sync_case(
                    TENANT_A, {**closure, 'segment': '   '}, prediction,
                    **base),
                'invalid_closure',
                'Closure record must include road and segment labels.',
                store=store, tenant=TENANT_A)
            self.assert_bridge_error(
                lambda: bridge.sync_case(
                    TENANT_A,
                    {**closure, 'first_seen_closed_at':
                     '2026-12-24T00:00:00'},
                    prediction, **base),
                'invalid_closure', 'Closure timestamps are invalid.',
                store=store, tenant=TENANT_A)
            self.assert_bridge_error(
                lambda: bridge.sync_case(
                    TENANT_A,
                    {**closure, 'last_seen_closed_at':
                     'bad-time-' + SECRET_MARKER},
                    prediction, **base),
                'invalid_closure', 'Closure timestamps are invalid.',
                secret=SECRET_MARKER, store=store, tenant=TENANT_A)
            self.assert_bridge_error(
                lambda: bridge.sync_case(
                    TENANT_A,
                    {**closure, 'road': 'Synthetic token=' + SECRET_MARKER},
                    prediction, **base),
                'secret_rejected',
                'Closure text must not contain secrets.',
                secret=SECRET_MARKER, store=store, tenant=TENANT_A)
            self.assert_bridge_error(
                lambda: bridge.sync_case(
                    TENANT_A,
                    {**closure, 'cause':
                     'Synthetic password=' + SECRET_MARKER},
                    prediction, **base),
                'secret_rejected',
                'Closure text must not contain secrets.',
                secret=SECRET_MARKER, store=store, tenant=TENANT_A)

            self.assert_bridge_error(
                lambda: bridge.sync_case(
                    TENANT_A, closure, None, **base),
                'invalid_prediction',
                'Prediction must be a mapping from closure_ml.',
                store=store, tenant=TENANT_A)
            for bad_prediction in (
                {**prediction, 'label': 'calibrated'},
                {**prediction, 'calibrated': True},
                {'cause_group': prediction['cause_group'],
                 'sample_size': prediction['sample_size'],
                 'p50_total_days': prediction['p50_total_days'],
                 'p80_total_days': prediction['p80_total_days']},
            ):
                self.assert_bridge_error(
                    lambda p=bad_prediction: bridge.sync_case(
                        TENANT_A, closure, p, **base),
                    'invalid_prediction',
                    'Prediction must carry early_estimate_not_calibrated '
                    'labelling with calibrated false.',
                    store=store, tenant=TENANT_A)
            self.assert_bridge_error(
                lambda: bridge.sync_case(
                    TENANT_A, closure,
                    {**prediction, 'sample_size': True}, **base),
                'invalid_prediction', 'Prediction sample size is invalid.',
                store=store, tenant=TENANT_A)
            self.assert_bridge_error(
                lambda: bridge.sync_case(
                    TENANT_A, closure,
                    {**prediction, 'cause_group': 'unknown'}, **base),
                'invalid_prediction', 'Prediction cause group is invalid.',
                store=store, tenant=TENANT_A)
            for bad_p50, bad_p80 in (
                (float('nan'), prediction['p80_total_days']),
                (-1.0, prediction['p80_total_days']),
                (prediction['p50_total_days'], 0.0001),
            ):
                self.assert_bridge_error(
                    lambda a=bad_p50, b=bad_p80: bridge.sync_case(
                        TENANT_A, closure,
                        {**prediction, 'p50_total_days': a,
                         'p80_total_days': b}, **base),
                    'invalid_prediction',
                    'Prediction duration range is invalid.',
                    store=store, tenant=TENANT_A)
            self.assert_bridge_error(
                lambda: bridge.sync_case(
                    TENANT_A, closure,
                    {**prediction, 'runway_hours': -1.0,
                     'breach_probability': 0.5}, **base),
                'invalid_prediction',
                'Prediction optional duration fields are invalid.',
                store=store, tenant=TENANT_A)
            self.assert_bridge_error(
                lambda: bridge.sync_case(
                    TENANT_A, closure,
                    {**prediction, 'breach_probability': 1.5}, **base),
                'invalid_prediction',
                'Prediction optional duration fields are invalid.',
                store=store, tenant=TENANT_A)

            self.assert_bridge_error(
                lambda: bridge.sync_case(
                    'bad tenant ' + SECRET_MARKER, closure, prediction,
                    **base),
                'invalid_request', 'Tenant id is invalid.',
                secret=SECRET_MARKER)
            self.assert_bridge_error(
                lambda: bridge.sync_case(
                    TENANT_A, closure, prediction,
                    actor='bad actor ' + SECRET_MARKER, at=T0),
                'invalid_request', 'Actor is invalid.',
                secret=SECRET_MARKER, store=store, tenant=TENANT_A)
            self.assert_bridge_error(
                lambda: bridge.sync_case(
                    TENANT_A, closure, prediction, actor='operator1',
                    requested_by='system', at=T0),
                'invalid_request',
                'Approval requester must be a human user.',
                store=store, tenant=TENANT_A)
            self.assert_bridge_error(
                lambda: bridge.sync_case(
                    TENANT_A, closure, prediction, actor='operator1',
                    gate='spend', at=T0),
                'invalid_request',
                'Spend approval requires an explicit amount_cents.',
                store=store, tenant=TENANT_A)
            self.assert_bridge_error(
                lambda: bridge.sync_case(
                    TENANT_A, closure, prediction, actor='operator1',
                    gate='other', at=T0),
                'invalid_request', 'Approval gate is invalid.',
                store=store, tenant=TENANT_A)
            self.assert_bridge_error(
                lambda: bridge.sync_case(
                    TENANT_A, closure, prediction, actor='operator1',
                    gate='dispatch', amount_cents=True, at=T0),
                'invalid_request', 'Approval amount_cents is invalid.',
                store=store, tenant=TENANT_A)
            self.assert_bridge_error(
                lambda: bridge.sync_case(
                    TENANT_A, closure, prediction, actor='operator1',
                    currency='aud', at=T0),
                'invalid_request', 'Approval currency is invalid.',
                store=store, tenant=TENANT_A)
            self.assert_bridge_error(
                lambda: bridge.sync_case(
                    TENANT_A, closure, prediction, actor='operator1',
                    severity='extreme', at=T0),
                'invalid_request', 'Workflow severity is invalid.',
                store=store, tenant=TENANT_A)

            closed_db = str(self.root / 'closed-workflow.sqlite3')
            closed_store = wf.PilotWorkflowStore(closed_db)
            closed_store.close()
            closed_bridge = bridge_mod.ClosureWorkflowBridge(closed_store)
            self.assert_bridge_error(
                lambda: closed_bridge.sync_case(
                    TENANT_A, closure, prediction, actor='operator1', at=T0),
                'storage_unavailable',
                'Workflow storage is unavailable.',
                secret=SECRET_MARKER)

        # No failed validation touched tenant cases.
        with wf.PilotWorkflowStore(self.wf_db) as store:
            self.assertEqual(store.list_cases(TENANT_A)['count'], 0)


if __name__ == '__main__':
    unittest.main()

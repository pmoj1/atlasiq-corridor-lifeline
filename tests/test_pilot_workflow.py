"""W0-W1 synthetic tests: workflow orchestration core + approval engine.

Disposable in-memory/temp SQLite, injected timestamps, synthetic labels
only. No network, sending, spending, dispatch, lodgement or external
calls. Proves case dedupe + timeline, three separately-granted gates,
payload-hash binding/material-change voiding, staleness blocking with
logged override, separation of duties, dollar-limit routing, bounded
snooze, expiry escalation with no auto-approval, legality gates, tenant
isolation and append-only timeline.
"""
import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_workflow as wf

T0 = datetime(2026, 12, 24, 2, 0, tzinfo=timezone.utc)
TENANT = 'ten_wf_alpha'
OTHER = 'ten_wf_bravo'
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


def mins(n):
    return T0 + timedelta(minutes=n)


class WorkflowCase(unittest.TestCase):
    def setUp(self):
        self.store = wf.PilotWorkflowStore(':memory:')
        self.addCleanup(self.store.close)

    def open_case(self, tenant=TENANT, fingerprint='fp-closure-1', **kw):
        result = self.store.open_case(
            tenant, site_id='site_leonora', site_label='Leonora satellite',
            corridor_label='Leonora corridor', actor='operator1',
            signal_ref='sig_1', signal_fingerprint=fingerprint,
            severity='high', signal_observed_at=T0, reading_at=T0,
            at=T0, **kw)
        return result

    def ready_case(self, tenant=TENANT, legality='conditional'):
        case = self.open_case(tenant)['case']
        cid = case['case_id']
        self.store.record_brief(tenant, cid, brief=BRIEF,
                                actor='operator1', decision_ref='dec_1',
                                at=mins(1))
        self.store.select_move(tenant, cid, move_id='alt_route',
                               actor='operator1', at=mins(2))
        if legality is not None:
            self.store.record_access(
                tenant, cid, legality=legality,
                conditions=['daylight only'], pack_version='pack-v1',
                actor='operator1', at=mins(3))
        return cid

    def grant_all(self, tenant=TENANT, user='boss1', limit=2_000_000,
                  order=0):
        for gate in wf.GATES:
            self.store.grant_approver(
                tenant, user_id=user, gate=gate, limit_cents=limit,
                escalation_order=order, actor='admin1', at=T0)

    def request_spend(self, cid, amount=900_000, **kw):
        return self.store.request_approval(
            TENANT, cid, gate='spend', requested_by='operator1',
            amount_cents=amount, payload={'move_id': 'alt_route'},
            at=mins(5), **kw)['approval']


class TestCaseCore(WorkflowCase):
    def test_signal_to_brief_timeline_complete(self):
        cid = self.ready_case()
        case = self.store.get_case(TENANT, cid)
        self.assertEqual(case['status'], 'open')
        self.assertEqual(case['selected_move_id'], 'alt_route')
        self.assertEqual(case['legality'], 'conditional')
        self.assertFalse(case['auto_approval_enabled'])
        kinds = [e['kind'] for e in
                 self.store.list_timeline(TENANT, cid)['items']]
        self.assertEqual(kinds, ['case_opened', 'brief_recorded',
                                 'move_selected', 'access_recorded'])

    def test_duplicate_fingerprint_idempotent(self):
        first = self.open_case()
        second = self.open_case()
        self.assertTrue(first['created'])
        self.assertFalse(second['created'])
        self.assertEqual(first['case']['case_id'],
                         second['case']['case_id'])
        self.assertEqual(
            self.store.list_timeline(
                TENANT, first['case']['case_id'])['count'], 1)

    def test_new_case_after_terminal_same_fingerprint(self):
        cid = self.open_case()['case']['case_id']
        self.store.resolve_case(TENANT, cid, actor='operator1',
                                reason='closure lifted', at=mins(10))
        again = self.open_case()
        self.assertTrue(again['created'])
        self.assertNotEqual(again['case']['case_id'], cid)

    def test_tenant_isolation(self):
        cid = self.ready_case()
        self.assertIsNone(self.store.get_case(OTHER, cid))
        self.assertEqual(self.store.list_cases(OTHER)['count'], 0)
        with self.assertRaises(wf.WorkflowNotFoundError):
            self.store.list_timeline(OTHER, cid)
        with self.assertRaises(wf.WorkflowNotFoundError):
            self.store.request_approval(
                OTHER, cid, gate='dispatch', requested_by='operator1',
                at=mins(5))

    def test_brief_validation_and_secret_rejection(self):
        cid = self.open_case()['case']['case_id']
        with self.assertRaises(wf.WorkflowValidationError):
            self.store.record_brief(TENANT, cid, brief={'moves': []},
                                    actor='operator1', at=T0)
        with self.assertRaises(wf.WorkflowSecretError):
            self.store.record_brief(
                TENANT, cid,
                brief={'moves': [{'move_id': 'm1',
                                  'label': 'token=synthetic-secret'}]},
                actor='operator1', at=T0)

    def test_monitoring_reject_resolve_stand_down(self):
        cid = self.ready_case()
        result = self.store.mark_monitoring(
            TENANT, cid, actor='boss1', reason='runway sufficient',
            at=mins(10))
        self.assertEqual(result['case']['status'], 'monitoring')
        cid2 = self.open_case(fingerprint='fp-2')['case']['case_id']
        with self.assertRaises(wf.WorkflowValidationError):
            self.store.reject_case(TENANT, cid2, actor='boss1', reason='',
                                   at=mins(10))
        self.store.reject_case(TENANT, cid2, actor='boss1',
                               reason='cost not justified', at=mins(10))
        self.assertEqual(self.store.get_case(TENANT, cid2)['status'],
                         'rejected')
        with self.assertRaises(wf.WorkflowStateError):
            self.store.resolve_case(TENANT, cid2, actor='boss1', at=mins(11))

    def test_timeline_append_only_triggers(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'wf.sqlite3'
            store = wf.PilotWorkflowStore(path)
            case = store.open_case(
                TENANT, site_id='s1', site_label='S1', corridor_label='C1',
                actor='operator1', at=T0)['case']
            store.close()
            db = sqlite3.connect(path)
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f'UPDATE {wf.TIMELINE_TABLE} SET summary = ?',
                           ('tampered',))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f'DELETE FROM {wf.CASES_TABLE}')
            db.close()
            self.assertTrue(case['case_id'].startswith('wfc_'))


class TestApprovalGates(WorkflowCase):
    def setUp(self):
        super().setUp()
        self.cid = self.ready_case()
        self.grant_all()

    def test_three_gates_separately_granted(self):
        spend = self.request_spend(self.cid)
        dispatch = self.store.request_approval(
            TENANT, self.cid, gate='dispatch', requested_by='operator1',
            payload={'permit_required': True}, at=mins(6))['approval']
        lodge = self.store.request_approval(
            TENANT, self.cid, gate='lodgement', requested_by='operator1',
            payload={'pack_version': 'pack-v1'}, at=mins(7))['approval']
        self.assertEqual(
            self.store.get_case(TENANT, self.cid)['status'],
            'awaiting_approval')
        # Approving spend implies neither dispatch nor lodgement.
        self.store.approve(TENANT, spend['approval_id'], actor='boss1',
                           at=mins(8))
        self.assertEqual(self.store.get_approval(
            TENANT, dispatch['approval_id'])['status'], 'pending')
        self.assertEqual(self.store.get_approval(
            TENANT, lodge['approval_id'])['status'], 'pending')
        self.store.approve(TENANT, dispatch['approval_id'], actor='boss1',
                           at=mins(9))
        self.store.approve(TENANT, lodge['approval_id'], actor='boss1',
                           at=mins(10))
        self.assertEqual(
            self.store.get_case(TENANT, self.cid)['status'], 'in_execution')
        # A dispatch-only grant holder cannot approve spend.
        self.store.grant_approver(TENANT, user_id='dispatcher1',
                                  gate='dispatch', actor='admin1', at=T0)
        spend2 = self.request_spend(self.cid, amount=100_000)
        self.store.grant_approver(TENANT, user_id='boss1', gate='spend',
                                  limit_cents=2_000_000, actor='admin1',
                                  at=T0, active=False)
        with self.assertRaises(wf.WorkflowForbiddenError):
            self.store.approve(TENANT, spend2['approval_id'],
                               actor='dispatcher1', at=mins(11))

    def test_reject_requires_reason_and_records_it(self):
        approval = self.request_spend(self.cid)
        with self.assertRaises(wf.WorkflowValidationError):
            self.store.reject(TENANT, approval['approval_id'],
                              actor='boss1', at=mins(6))
        result = self.store.reject(TENANT, approval['approval_id'],
                                   actor='boss1', reason='too expensive',
                                   at=mins(6))
        self.assertEqual(result['approval']['status'], 'rejected')
        self.assertEqual(result['approval']['decision_reason'],
                         'too expensive')
        self.assertEqual(result['case']['status'], 'open')
        with self.assertRaises(wf.WorkflowStateError):
            self.store.approve(TENANT, approval['approval_id'],
                               actor='boss1', at=mins(7))

    def test_spend_requires_amount_integer_cents(self):
        with self.assertRaises(wf.WorkflowValidationError):
            self.store.request_approval(
                TENANT, self.cid, gate='spend', requested_by='operator1',
                at=mins(5))
        with self.assertRaises(wf.WorkflowValidationError):
            self.request_spend(self.cid, amount=9000.50)

    def test_card_payload_honesty_labels(self):
        approval = self.request_spend(self.cid)
        card = self.store.approval_card(TENANT, approval['approval_id'],
                                        at=mins(6))
        self.assertEqual(card['gate_label'], 'SPEND')
        self.assertEqual(card['selected_move']['move_id'], 'alt_route')
        self.assertEqual(len(card['alternatives']), 1)
        self.assertFalse(card['honesty']['calibrated_probability'])
        self.assertEqual(card['honesty']['savings_basis'], 'modelled')
        self.assertFalse(card['is_stale'])
        self.assertEqual(card['external_calls'], 0)

    def test_awaiting_queue(self):
        approval = self.request_spend(self.cid)
        queue = self.store.list_approvals(TENANT, awaiting_user='boss1')
        self.assertEqual([a['approval_id'] for a in queue['items']],
                         [approval['approval_id']])


class TestPayloadBinding(WorkflowCase):
    def setUp(self):
        super().setUp()
        self.cid = self.ready_case()
        self.grant_all()

    def test_material_change_voids_pending(self):
        approval = self.request_spend(self.cid)
        changed = dict(BRIEF)
        changed['moves'] = [dict(BRIEF['moves'][0], cost_cents=1_100_000),
                            BRIEF['moves'][1]]
        result = self.store.record_brief(TENANT, self.cid, brief=changed,
                                         actor='operator1', at=mins(10))
        self.assertEqual(result['voided_approvals'],
                         [approval['approval_id']])
        self.assertEqual(self.store.get_approval(
            TENANT, approval['approval_id'])['status'], 'voided')
        with self.assertRaises(wf.WorkflowStateError):
            self.store.approve(TENANT, approval['approval_id'],
                               actor='boss1', at=mins(11))

    def test_move_and_access_change_void(self):
        approval = self.request_spend(self.cid)
        self.store.select_move(TENANT, self.cid, move_id='monitor',
                               actor='operator1', at=mins(10))
        self.assertEqual(self.store.get_approval(
            TENANT, approval['approval_id'])['status'], 'voided')
        approval2 = self.request_spend(self.cid, amount=100_000)
        self.store.record_access(TENANT, self.cid, legality='legal',
                                 pack_version='pack-v2', actor='operator1',
                                 at=mins(12))
        self.assertEqual(self.store.get_approval(
            TENANT, approval2['approval_id'])['status'], 'voided')

    def test_stand_down_voids_unactioned(self):
        approval = self.request_spend(self.cid)
        result = self.store.stand_down(TENANT, self.cid, actor='operator1',
                                       at=mins(10))
        self.assertEqual(result['voided_approvals'],
                         [approval['approval_id']])
        self.assertEqual(result['case']['status'], 'resolved')


class TestStaleness(WorkflowCase):
    def setUp(self):
        super().setUp()
        self.cid = self.ready_case()
        self.grant_all()

    def test_stale_blocks_approve_not_reject(self):
        approval = self.request_spend(self.cid)
        # Signal threshold 120m, reading 240m: at +180m signal is stale.
        with self.assertRaises(wf.WorkflowStaleError):
            self.store.approve(TENANT, approval['approval_id'],
                               actor='boss1', at=mins(180))
        self.assertEqual(self.store.get_approval(
            TENANT, approval['approval_id'])['status'], 'pending')
        card = self.store.approval_card(TENANT, approval['approval_id'],
                                        at=mins(180))
        self.assertTrue(card['is_stale'])
        self.assertEqual(card['stale_fields'][0]['field'], 'signal')
        result = self.store.reject(TENANT, approval['approval_id'],
                                   actor='boss1', reason='data too old',
                                   at=mins(181))
        self.assertEqual(result['approval']['status'], 'rejected')

    def test_refresh_clears_staleness(self):
        approval = self.request_spend(self.cid)
        self.store.refresh_data(TENANT, self.cid, actor='operator1',
                                signal_observed_at=mins(170),
                                reading_at=mins(170), at=mins(170))
        result = self.store.approve(TENANT, approval['approval_id'],
                                    actor='boss1', at=mins(180))
        self.assertEqual(result['approval']['status'], 'approved')

    def test_stale_override_logged(self):
        approval = self.request_spend(self.cid)
        result = self.store.approve(
            TENANT, approval['approval_id'], actor='boss1', at=mins(180),
            stale_override_reason='confirmed by phone with site')
        self.assertEqual(result['approval']['stale_override_reason'],
                         'confirmed by phone with site')
        entry = [e for e in self.store.list_timeline(TENANT, self.cid)['items']
                 if e['kind'] == 'approval_approved'][0]
        self.assertEqual(entry['detail']['stale_fields'], ['signal'])

    def test_missing_timestamps_block(self):
        case = self.store.open_case(
            TENANT, site_id='s2', site_label='S2', corridor_label='C2',
            actor='operator1', at=T0)['case']
        approval = self.store.request_approval(
            TENANT, case['case_id'], gate='spend',
            requested_by='operator1', amount_cents=10_000, at=mins(1),
        )['approval']
        with self.assertRaises(wf.WorkflowStaleError):
            self.store.approve(TENANT, approval['approval_id'],
                               actor='boss1', at=mins(2))


class TestSoDAndLimits(WorkflowCase):
    def setUp(self):
        super().setUp()
        self.cid = self.ready_case()

    def test_sod_routing_and_second_approver(self):
        self.grant_all(user='operator1')
        with self.assertRaises(wf.WorkflowLimitError):
            self.request_spend(self.cid, amount=100_000)
        self.grant_all(user='boss1', order=1)
        approval = self.request_spend(self.cid, amount=900_000,
                                      approver_user_id='operator1')
        self.assertEqual(approval['approver_user_id'], 'boss1')
        with self.assertRaises(wf.WorkflowForbiddenError):
            self.store.approve(TENANT, approval['approval_id'],
                               actor='operator1', at=mins(6))
        result = self.store.approve(TENANT, approval['approval_id'],
                                    actor='boss1', at=mins(6))
        self.assertEqual(result['approval']['status'], 'approved')

    def test_self_approve_below_threshold_only_if_enabled(self):
        self.grant_all(user='operator1')
        self.store.update_settings(
            TENANT, actor='admin1', at=T0,
            allow_self_approve_below_threshold=True)
        small = self.request_spend(self.cid, amount=100_000)
        self.assertEqual(small['approver_user_id'], 'operator1')
        self.store.approve(TENANT, small['approval_id'],
                           actor='operator1', at=mins(6))
        # Above the A$5,000 SoD threshold self-approval stays blocked.
        with self.assertRaises(wf.WorkflowLimitError):
            self.request_spend(self.cid, amount=900_000)

    def test_dollar_limit_auto_routes_higher(self):
        self.store.grant_approver(TENANT, user_id='junior1', gate='spend',
                                  limit_cents=500_000, actor='admin1', at=T0)
        self.store.grant_approver(TENANT, user_id='boss1', gate='spend',
                                  limit_cents=2_000_000, escalation_order=1,
                                  actor='admin1', at=T0)
        approval = self.request_spend(self.cid, amount=900_000,
                                      approver_user_id='junior1')
        self.assertEqual(approval['approver_user_id'], 'boss1')
        with self.assertRaises(wf.WorkflowForbiddenError):
            self.store.approve(TENANT, approval['approval_id'],
                               actor='junior1', at=mins(6))
        with self.assertRaises(wf.WorkflowLimitError):
            self.request_spend(self.cid, amount=3_000_000)

    def test_limit_rechecked_at_decision_time(self):
        self.grant_all()
        approval = self.request_spend(self.cid)
        self.store.grant_approver(TENANT, user_id='boss1', gate='spend',
                                  limit_cents=100_000, actor='admin1',
                                  at=mins(6))
        with self.assertRaises(wf.WorkflowLimitError):
            self.store.approve(TENANT, approval['approval_id'],
                               actor='boss1', at=mins(7))


class TestExpirySnooze(WorkflowCase):
    def setUp(self):
        super().setUp()
        self.cid = self.ready_case()
        self.grant_all(user='boss1', order=0)
        self.grant_all(user='boss2', order=1)

    def test_expiry_escalates_never_auto_approves(self):
        approval = self.store.request_approval(
            TENANT, self.cid, gate='spend', requested_by='operator1',
            amount_cents=900_000, expires_in_minutes=30,
            at=mins(5))['approval']
        self.assertEqual(approval['approver_user_id'], 'boss1')
        result = self.store.expire_due(TENANT, at=mins(36))
        self.assertEqual(result['expired'], [approval['approval_id']])
        self.assertEqual(result['auto_approved'], 0)
        self.assertEqual(self.store.get_approval(
            TENANT, approval['approval_id'])['status'], 'expired')
        escalated = result['escalated'][0]
        self.assertEqual(escalated['approver_user_id'], 'boss2')
        self.assertEqual(escalated['supersedes_id'], approval['approval_id'])
        self.assertEqual(escalated['payload_hash'], approval['payload_hash'])
        self.assertEqual(escalated['status'], 'pending')
        # Second expiry with nobody left: expires, still not approved.
        result2 = self.store.expire_due(TENANT, at=mins(36 + 241))
        self.assertEqual(result2['escalated'], [])
        self.assertEqual(self.store.get_approval(
            TENANT, escalated['approval_id'])['status'], 'expired')
        approved = self.store.list_approvals(TENANT, status='approved')
        self.assertEqual(approved['count'], 0)

    def test_decide_after_expiry_raises_and_escalates(self):
        approval = self.store.request_approval(
            TENANT, self.cid, gate='dispatch', requested_by='operator1',
            expires_in_minutes=30, at=mins(5))['approval']
        with self.assertRaises(wf.WorkflowStateError):
            self.store.approve(TENANT, approval['approval_id'],
                               actor='boss1', at=mins(40))
        self.assertEqual(self.store.get_approval(
            TENANT, approval['approval_id'])['status'], 'expired')
        pending = self.store.list_approvals(TENANT, status='pending')
        self.assertEqual(pending['items'][0]['approver_user_id'], 'boss2')

    def test_snooze_bounded(self):
        approval = self.request_spend(self.cid)
        first = self.store.snooze_approval(
            TENANT, approval['approval_id'], actor='boss1', at=mins(6))
        self.assertEqual(first['approval']['snooze_count'], 1)
        self.store.snooze_approval(TENANT, approval['approval_id'],
                                   actor='boss1', at=mins(7))
        with self.assertRaises(wf.WorkflowStateError):
            self.store.snooze_approval(TENANT, approval['approval_id'],
                                       actor='boss1', at=mins(8))
        self.assertEqual(self.store.get_approval(
            TENANT, approval['approval_id'])['status'], 'pending')


class TestLegalityGates(WorkflowCase):
    def test_unknown_blocks_lodgement_only(self):
        cid = self.ready_case(legality='unknown')
        self.grant_all()
        with self.assertRaises(wf.WorkflowStateError):
            self.store.request_approval(
                TENANT, cid, gate='lodgement', requested_by='operator1',
                at=mins(5))
        with self.assertRaises(wf.WorkflowStateError):
            self.store.request_approval(
                TENANT, cid, gate='dispatch', requested_by='operator1',
                payload={'permit_required': True}, at=mins(5))
        spend = self.request_spend(cid, amount=100_000)
        self.assertEqual(spend['status'], 'pending')

    def test_illegal_blocks_dispatch_and_lodgement(self):
        cid = self.ready_case(legality='illegal')
        self.grant_all()
        for gate in ('dispatch', 'lodgement'):
            with self.assertRaises(wf.WorkflowStateError):
                self.store.request_approval(
                    TENANT, cid, gate=gate, requested_by='operator1',
                    at=mins(5))

    def test_no_access_record_blocks_lodgement(self):
        cid = self.ready_case(legality=None)
        self.grant_all()
        with self.assertRaises(wf.WorkflowStateError):
            self.store.request_approval(
                TENANT, cid, gate='lodgement', requested_by='operator1',
                at=mins(5))


class TestModuleHygiene(unittest.TestCase):
    def test_no_network_or_sending_imports(self):
        source = Path(wf.__file__).read_text()
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(a.name.split('.')[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        self.assertFalse(imported & {
            'socket', 'ssl', 'http', 'urllib', 'requests', 'httpx',
            'smtplib', 'email', 'subprocess', 'asyncio'})


if __name__ == '__main__':
    unittest.main()

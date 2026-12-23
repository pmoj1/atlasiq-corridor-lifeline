"""Focused synthetic tests for W3+W5 pilot_workflow_chaser (no sending)."""
import hashlib
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone

from corridor_lifeline.pilot_workflow_chaser import (
    PilotWorkflowChaserService,
    WorkflowChaserPermissionError,
    WorkflowChaserRateLimitError,
    WorkflowChaserStateError,
    WorkflowChaserTokenError,
    WorkflowChaserValidationError,
)

T0 = datetime(2026, 12, 24, 2, 0, tzinfo=timezone.utc)
CHASE = 'chs_' + 'a' * 24
CHASE2 = 'chs_' + 'b' * 24


def at(minutes):
    return T0 + timedelta(minutes=minutes)


class WorkflowChaserTests(unittest.TestCase):
    def setUp(self):
        self.svc = PilotWorkflowChaserService(':memory:')
        self.addCleanup(self.svc.close)
        self.svc.bootstrap_admin('tenant-a', 'admin-1', at=T0)
        for user, caps in (
                ('op-1', ('can_operate',)),
                ('viewer-1', ('can_view',)),
                ('approver-1', ('can_approve_dispatch',))):
            for cap in caps:
                self.svc.grant_capability('tenant-a', 'admin-1', user, cap,
                                          at=T0)

    def make_thread(self, chase=CHASE, tenant='tenant-a', actor='op-1',
                    **kw):
        return self.svc.create_thread(
            tenant, actor, chase_id=chase, case_id='case-1',
            supplier_contact_label='Fuel supplier desk',
            subject_label='Diesel load to Leonora', at=T0, **kw)

    # W5 capabilities -------------------------------------------------------
    def test_bootstrap_once_and_last_admin_protected(self):
        with self.assertRaises(WorkflowChaserStateError):
            self.svc.bootstrap_admin('tenant-a', 'admin-2', at=T0)
        with self.assertRaises(WorkflowChaserStateError):
            self.svc.revoke_capability('tenant-a', 'admin-1', 'admin-1',
                                       'can_administer', at=T0)
        caps = self.svc.capabilities_for('tenant-a', 'op-1')
        self.assertIn('can_view', caps['effective'])  # operate implies view

    def test_viewer_cannot_mutate_operator_cannot_administer(self):
        with self.assertRaises(WorkflowChaserPermissionError):
            self.make_thread(actor='viewer-1')
        with self.assertRaises(WorkflowChaserPermissionError):
            self.svc.update_settings('tenant-a', 'op-1',
                                     sending_enabled=True, at=T0)
        with self.assertRaises(WorkflowChaserPermissionError):
            self.svc.grant_capability('tenant-a', 'op-1', 'x-1', 'can_view',
                                      at=T0)
        # viewer can read queue/settings
        self.assertEqual(
            self.svc.list_queue('tenant-a', 'viewer-1', at=T0)['total'], 0)
        self.assertFalse(self.svc.get_settings(
            'tenant-a', 'viewer-1', at=T0)['sending_enabled'])

    def test_settings_defaults_kill_switch_off_and_audit(self):
        settings = self.svc.get_settings('tenant-a', 'admin-1', at=T0)
        self.assertFalse(settings['sending_enabled'])
        self.assertFalse(settings['auto_send_enabled'])
        self.assertEqual(settings['provider'], 'fake')
        with self.assertRaises(WorkflowChaserValidationError):
            self.svc.update_settings('tenant-a', 'admin-1',
                                     reminder_minutes=600,
                                     escalation_minutes=480, at=T0)
        out = self.svc.update_settings(
            'tenant-a', 'admin-1', reminder_minutes=60,
            escalation_roster=['coordinator', 'ops-manager'], at=at(1))
        self.assertEqual(out['settings']['reminder_minutes'], 60)
        actions = [e['action'] for e in
                   self.svc.list_events('tenant-a', 'admin-1')['items']]
        self.assertIn('settings_updated', actions)

    # W3 thread link + token -------------------------------------------------
    def test_token_hashed_at_rest_scoped_and_expiring(self):
        made = self.make_thread()
        raw = made['reply_token']
        self.assertTrue(raw.startswith('atr_'))
        self.assertNotIn('reply_token_hash', made['thread'])
        stored = self.svc._db.execute(
            'SELECT reply_token_hash FROM pilot_workflow_chaser_threads'
        ).fetchone()[0]
        self.assertEqual(stored, hashlib.sha256(raw.encode()).hexdigest())
        self.assertNotEqual(stored, raw)
        ctx = self.svc.get_reply_context(raw, at=at(5))
        self.assertEqual(ctx['subject_label'], 'Diesel load to Leonora')
        self.assertNotIn('tenant_id', ctx)
        with self.assertRaises(WorkflowChaserTokenError):
            self.svc.get_reply_context('atr_' + 'x' * 40, at=at(5))
        with self.assertRaises(WorkflowChaserTokenError):  # expired (72h)
            self.svc.get_reply_context(raw, at=at(4320))

    def test_token_rotate_and_revoke(self):
        made = self.make_thread()
        old = made['reply_token']
        tid = made['thread']['thread_id']
        rotated = self.svc.rotate_reply_token('tenant-a', 'op-1', tid,
                                              at=at(1))
        with self.assertRaises(WorkflowChaserTokenError):
            self.svc.get_reply_context(old, at=at(2))
        self.svc.get_reply_context(rotated['reply_token'], at=at(2))
        self.svc.revoke_reply_token('tenant-a', 'op-1', tid, at=at(3))
        with self.assertRaises(WorkflowChaserTokenError):
            self.svc.submit_reply(rotated['reply_token'],
                                  response_status='docket_provided', at=at(4))

    def test_duplicate_chase_thread_conflicts_and_tenant_isolation(self):
        self.make_thread()
        with self.assertRaises(Exception):
            self.make_thread()
        self.svc.bootstrap_admin('tenant-b', 'admin-b', at=T0)
        other = self.svc.create_thread(
            'tenant-b', 'admin-b', chase_id=CHASE, case_id='case-9',
            supplier_contact_label='Other desk', subject_label='Load',
            at=T0)
        self.assertNotEqual(other['thread']['tenant_id'], 'tenant-a')
        self.assertIsNone(self.svc.get_thread(
            'tenant-a', 'op-1', other['thread']['thread_id'], at=T0))
        with self.assertRaises(WorkflowChaserPermissionError):
            self.svc.list_queue('tenant-b', 'op-1', at=T0)

    def test_supplier_reply_eta_breach_idempotency_and_rate_limit(self):
        self.svc.update_settings('tenant-a', 'admin-1',
                                 max_replies_per_hour=2, at=T0)
        made = self.make_thread(latest_safe_arrival_at=at(600))
        raw = made['reply_token']
        out = self.svc.submit_reply(
            raw, response_status='eta_confirmed', eta_at=at(900),
            idempotency_key='reply-1', at=at(10))
        self.assertTrue(out['eta_breach'])
        self.assertEqual(out['thread']['status'], 'exception')
        replay = self.svc.submit_reply(
            raw, response_status='eta_confirmed', eta_at=at(900),
            idempotency_key='reply-1', at=at(11))
        self.assertFalse(replay['changed'])
        self.svc.submit_reply(raw, response_status='eta_revised',
                              eta_at=at(500), at=at(12))
        with self.assertRaises(WorkflowChaserRateLimitError):
            self.svc.submit_reply(raw, response_status='docket_provided',
                                  at=at(13))
        replies = self.svc.list_replies(
            'tenant-a', 'viewer-1', made['thread']['thread_id'])
        self.assertEqual(replies['count'], 2)

    def test_manual_phone_reply_and_close_revokes_token(self):
        made = self.make_thread()
        tid = made['thread']['thread_id']
        out = self.svc.record_manual_reply(
            'tenant-a', 'op-1', tid, response_status='eta_confirmed',
            eta_at=at(300), note='Confirmed by phone', at=at(5))
        self.assertEqual(out['thread']['status'], 'responded')
        self.assertEqual(out['reply']['source'], 'operator_manual')
        self.svc.close_thread('tenant-a', 'op-1', tid, at=at(6))
        with self.assertRaises(WorkflowChaserTokenError):
            self.svc.get_reply_context(made['reply_token'], at=at(7))

    # W3 draft gate + kill switch + fake outbox ------------------------------
    def test_draft_cannot_queue_unapproved_then_fake_dispatch(self):
        made = self.make_thread()
        tid = made['thread']['thread_id']
        draft = self.svc.create_draft(
            'tenant-a', 'op-1', tid, kind='eta_request',
            body='Please confirm ETA.', at=at(1))['draft']
        with self.assertRaises(WorkflowChaserStateError):
            self.svc.enqueue_draft('tenant-a', 'op-1', draft['draft_id'],
                                   at=at(2))
        # approver capability may review; viewer may not
        with self.assertRaises(WorkflowChaserPermissionError):
            self.svc.approve_draft('tenant-a', 'viewer-1', draft['draft_id'],
                                   at=at(2))
        self.svc.approve_draft('tenant-a', 'approver-1', draft['draft_id'],
                               at=at(3))
        queued = self.svc.enqueue_draft('tenant-a', 'op-1',
                                        draft['draft_id'], at=at(4))
        self.assertEqual(queued['delivery']['status'], 'queued')
        again = self.svc.enqueue_draft('tenant-a', 'op-1',
                                       draft['draft_id'], at=at(5))
        self.assertFalse(again['changed'])
        # kill switch off by default: dispatch blocked, draft preserved
        blocked = self.svc.dispatch_fake_outbox('tenant-a', at=at(6))
        self.assertEqual(blocked['dispatched'], 0)
        self.assertEqual(blocked['blocked_by_kill_switch'], 1)
        self.assertEqual(blocked['external_calls'], 0)
        self.svc.set_sending_enabled('tenant-a', 'admin-1', True, at=at(7))
        sent = self.svc.dispatch_fake_outbox('tenant-a', at=at(8))
        self.assertEqual(sent['dispatched'], 1)
        self.assertEqual(sent['items'][0]['status'], 'sent_fake')
        self.assertEqual(sent['items'][0]['provider'], 'fake')

    def test_auto_send_gate_excludes_escalation_and_stand_down(self):
        made = self.make_thread(recipient_preapproved=True)
        tid = made['thread']['thread_id']
        routine = self.svc.create_draft(
            'tenant-a', 'op-1', tid, kind='eta_request', body='ETA please',
            template_label='eta-v1', template_preapproved=True,
            at=at(1))['draft']
        with self.assertRaises(WorkflowChaserStateError):  # switches off
            self.svc.auto_enqueue_draft('tenant-a', 'system',
                                        routine['draft_id'], at=at(2))
        self.svc.update_settings('tenant-a', 'admin-1', sending_enabled=True,
                                 auto_send_enabled=True, at=at(3))
        out = self.svc.auto_enqueue_draft('tenant-a', 'system',
                                          routine['draft_id'], at=at(4))
        self.assertEqual(out['delivery']['status'], 'queued')
        for kind in ('escalation', 'stand_down'):
            draft = self.svc.create_draft(
                'tenant-a', 'op-1', tid, kind=kind, body='Human only',
                template_preapproved=True, at=at(5))['draft']
            with self.assertRaises(WorkflowChaserStateError):
                self.svc.auto_enqueue_draft('tenant-a', 'system',
                                            draft['draft_id'], at=at(6))

    # W3 timers ---------------------------------------------------------------
    def test_timer_sweep_reminder_then_escalation_idempotent(self):
        self.svc.update_settings(
            'tenant-a', 'admin-1', reminder_minutes=60,
            escalation_minutes=180,
            escalation_roster=['coordinator', 'ops-manager'], at=T0)
        made = self.make_thread()
        tid = made['thread']['thread_id']
        self.assertEqual(self.svc.run_timer_sweep('tenant-a', at=at(30))
                         ['count'], 0)
        first = self.svc.run_timer_sweep('tenant-a', at=at(60))
        self.assertEqual([a['action'] for a in first['actions']],
                         ['reminder_due'])
        self.assertEqual(self.svc.run_timer_sweep('tenant-a', at=at(61))
                         ['count'], 0)  # once per cycle
        esc = self.svc.run_timer_sweep('tenant-a', at=at(180))
        self.assertEqual(esc['actions'][0]['action'], 'timer_escalated')
        self.assertEqual(esc['actions'][0]['escalated_to_label'],
                         'coordinator')
        thread = self.svc.get_thread('tenant-a', 'op-1', tid, at=at(180))
        self.assertEqual(thread['status'], 'escalated')
        self.assertEqual(thread['pending_draft_count'], 2)
        # escalation draft still needs human approval before queueing
        with self.assertRaises(WorkflowChaserStateError):
            self.svc.enqueue_draft('tenant-a', 'op-1',
                                   esc['actions'][0]['draft_id'], at=at(181))
        esc2 = self.svc.run_timer_sweep('tenant-a', at=at(360))
        self.assertEqual(esc2['actions'][0]['escalated_to_label'],
                         'ops-manager')
        self.assertEqual(esc2['actions'][0]['escalation_level'], 2)

    def test_reply_resets_timer_cycle(self):
        made = self.make_thread()
        self.svc.submit_reply(made['reply_token'],
                              response_status='delay_notified', at=at(100))
        timers = self.svc.evaluate_timers('tenant-a', 'op-1', at=at(110))
        self.assertEqual(timers['items'][0]['timer_state'], 'scheduled')

    # W5 queue -----------------------------------------------------------------
    def test_queue_sorted_by_time_to_breach_and_summary(self):
        late = self.make_thread(chase=CHASE, latest_safe_arrival_at=at(900))
        early = self.make_thread(chase=CHASE2,
                                 latest_safe_arrival_at=at(300))
        queue = self.svc.list_queue('tenant-a', 'viewer-1', at=T0)
        self.assertEqual([i['thread_id'] for i in queue['items']],
                         [early['thread']['thread_id'],
                          late['thread']['thread_id']])
        overdue = self.svc.list_queue('tenant-a', 'viewer-1',
                                      overdue_only=True, at=at(481))
        self.assertEqual(overdue['total'], 2)
        summary = self.svc.queue_summary('tenant-a', 'viewer-1', at=T0)
        self.assertEqual(summary['by_status']['awaiting_reply'], 2)
        self.assertFalse(summary['sending_enabled'])

    def test_validation_rejects_pii_and_secrets(self):
        with self.assertRaises(WorkflowChaserValidationError):
            self.svc.create_thread(
                'tenant-a', 'op-1', chase_id=CHASE, case_id='case-1',
                supplier_contact_label='desk@example.com',
                subject_label='Load', at=T0)
        made = self.make_thread()
        with self.assertRaises(WorkflowChaserValidationError):
            self.svc.create_draft(
                'tenant-a', 'op-1', made['thread']['thread_id'],
                kind='eta_request', body='token=abc123', at=T0)

    def test_events_append_only(self):
        self.make_thread()
        with self.assertRaises(sqlite3.Error):
            self.svc._db.execute(
                "UPDATE pilot_workflow_chaser_events SET actor='x'")
        self.svc._db.rollback()


if __name__ == '__main__':
    unittest.main()

"""A492 pilot data-retention and purge gate proof.

PILOT-GATE work, not another registry. Audit first (read-only, not duplicated):
``corridor_lifeline/pilot_retention.py`` (A304 retention policy, dry-run plan,
separate execute, count-only audit event), ``tests/test_pilot_retention.py``
(8 existing unit tests) and the existing tenant and document store deletion
apis (``PilotStore.delete_site_readings``, ``FeedbackStore`` file-backed
``pilot_feedback``, ``PilotDocumentStore.delete_upload``,
``TenantAuditLog.append``/``query``/``verify_chain``).

This gate adds independent lifecycle/boundary/isolation evidence:
- exact retention-cutoff purge, cutoff + 1 microsecond retained, partially
  expired reading sites deferred untouched, and a foreign tenant holding the
  same site id completely untouched;
- a category-selective policy (only feedback enabled) requires/touches no
  disabled-category store and no default retention window deletes anything;
- replay of the same plan is idempotent with no duplicate audit event or
  audit row, and a fresh post-purge plan is a no-op;
- plan/receipt/audit event/tenant audit trail contain no record content,
  secret, password/token hash, filename, foreign tenant or actor email, and
  the count-only event is persisted once into the own-tenant hash-chained
  ``TenantAuditLog``.

Tests-only lane: deterministic synthetic fixtures on temp SQLite files on SSD;
no production gap was proven so no backend module was changed. Purge here is
logical database deletion (not secure disk erasure/backup deletion); audit
rows remain append-only by policy. No real deployment, DNS, secrets, provider
calls, signups, email or buyer contact. **NOT YET READY FOR PILOTS** retained.
"""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from corridor_lifeline import feedback_loop, pilot_document_store
from corridor_lifeline import pilot_retention as retention
from corridor_lifeline.feedback_loop import FeedbackStore
from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.pilot_document_store import PilotDocumentStore
from corridor_lifeline.tenant_audit import TenantAuditLog
from corridor_lifeline.tenant_auth import TenantAuthStore


class PilotDataRetentionGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.auth_path = root / 'auth.sqlite3'
        self.pilot_path = root / 'pilot.sqlite3'
        self.now = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)
        self.auth = TenantAuthStore(self.auth_path, iterations=1000)
        self.addCleanup(self.auth.close)
        self.pilot = PilotStore(self.pilot_path)
        self.addCleanup(self.pilot.close)
        self.feedback = FeedbackStore(self.pilot_path)
        self.addCleanup(self.feedback.close)
        self.docs = PilotDocumentStore(self.pilot_path)
        self.addCleanup(self.docs.close)
        self.tenant_audit = TenantAuditLog(
            self.pilot_path, now=lambda: self.now)
        self.addCleanup(self.tenant_audit.close)
        self.acct_a = self._make_account('alpha')
        self.acct_b = self._make_account('bravo')
        self.policy = retention.RetentionPolicy(
            readings_days=30, feedback_days=90, documents_days=365,
            policy_id='a492-gate-policy')

    def _make_account(self, label):
        password = f'A492-Synthetic-Password-{label}-7c2d'
        email = f'a492-{label}@example.invalid'
        tenant_id = self.auth.create_tenant(f'A492 Synthetic Tenant {label}')
        user_id = self.auth.create_user(tenant_id, email, password)
        token, principal = self.auth.authenticate(email, password)
        return {
            'tenant_id': tenant_id, 'email': email, 'password': password,
            'user_id': user_id, 'token': token, 'principal': principal,
        }

    def _iso(self, when):
        return when.astimezone(timezone.utc).isoformat(timespec='microseconds')

    def _seed_reading(self, acct, site_id, when, level=185000):
        measured = when if isinstance(when, str) else self._iso(when)
        reading = {
            'site_id': site_id, 'measured_at': measured,
            'tank_capacity_l': 500000, 'fuel_level_l': level,
            'burn_lph': 4200, 'reserve_l': 50000,
            'next_delivery_at': None, 'next_delivery_l': None,
            'delivery_confirmed': False,
        }
        self.pilot.insert_readings(
            acct['tenant_id'], [reading], actor=acct['email'], source='manual')
        return reading

    def _seed_feedback(self, acct, when, title, message):
        with patch.object(feedback_loop, '_stamp', return_value=self._iso(when)):
            return self.feedback.create_feedback(
                acct['tenant_id'],
                {'category': 'bug', 'title': title, 'message': message},
                actor=acct['email'])

    def _seed_document(self, acct, when, filename, content):
        with patch.object(pilot_document_store, '_stamp', return_value=self._iso(when)):
            result = self.docs.ingest(
                acct['tenant_id'], filename, content, content_type='text/csv',
                actor=acct['email'])
        self.assertTrue(result['ok'], result)
        return result

    def _snapshot(self, acct):
        tenant_id = acct['tenant_id']
        return {
            'readings': sorted(
                (row['id'], row['site_id'], row['measured_at'])
                for row in self.pilot.export_readings(tenant_id)),
            'pilot_audit': [
                row['id'] for row in self.pilot.list_audit(tenant_id, limit=500)],
            'feedback': [
                row['id'] for row in self.feedback.list_feedback(tenant_id, limit=500)],
            'documents': [
                row['upload_id'] for row in self.docs.list_uploads(tenant_id, limit=500)],
            'tenant_audit': [
                row['id'] for row in self.tenant_audit.query(tenant_id, limit=500)],
        }

    def _plan(self, acct, policy=None, **overrides):
        kwargs = {
            'auth': self.auth, 'policy': policy or self.policy,
            'pilot_store': self.pilot, 'feedback_store': self.feedback,
            'document_store': self.docs, 'now': self.now,
        }
        kwargs.update(overrides)
        return retention.build_retention_plan(acct['principal'], **kwargs)

    def _execute(self, plan, acct, **overrides):
        kwargs = {
            'auth': self.auth, 'pilot_store': self.pilot,
            'feedback_store': self.feedback, 'document_store': self.docs,
            'now': self.now,
        }
        kwargs.update(overrides)
        return retention.execute_retention_plan(plan, acct['principal'], **kwargs)

    def _secret_content_markers(self, *extra):
        return (
            'A492-FEEDBACK-LEAK-TOKEN', 'A492-FEEDBACK-PASSWORD-HINT',
            'A492-EXPIRED-FEEDBACK-TITLE', 'A492-RETAINED-FEEDBACK-TITLE',
            'A492-RETAINED-BODY', 'A492-B-FEEDBACK-BODY',
            'A492-EXPIRED-DOC-CELL', 'A492-RETAINED-DOC-CELL',
            'A492-B-DOC-CELL', 'a492-expired-secret.csv',
            'a492-retained-secret.csv', 'a492-b-secret.csv',
            self.acct_a['password'], self.acct_b['password'],
            self.acct_a['token'], self.acct_b['token'],
            self.acct_a['email'], self.acct_b['email'],
            *extra,
        )

    def test_cutoff_purges_only_expired_own_tenant_records_and_keeps_same_site_foreign_rows(self):
        cutoff_read = self.now - timedelta(days=30)
        cutoff_feedback = self.now - timedelta(days=90)
        cutoff_doc = self.now - timedelta(days=365)
        shared_site = 'a492-shared-expired-site'
        self._seed_reading(self.acct_a, shared_site, cutoff_read)
        self._seed_reading(self.acct_a, shared_site, cutoff_read - timedelta(days=5))
        retained_reading = self._seed_reading(
            self.acct_a, 'a492-retained-site', cutoff_read + timedelta(microseconds=1))
        self._seed_reading(
            self.acct_a, 'a492-mixed-site', cutoff_read - timedelta(days=1))
        mixed_retained = self._seed_reading(
            self.acct_a, 'a492-mixed-site', cutoff_read + timedelta(microseconds=1))
        foreign_same_site = self._seed_reading(
            self.acct_b, shared_site, cutoff_read - timedelta(days=100))
        expired_feedback = self._seed_feedback(
            self.acct_a, cutoff_feedback, 'A492-EXPIRED-FEEDBACK-TITLE',
            'password=A492-FEEDBACK-PASSWORD-HINT token=A492-FEEDBACK-LEAK-TOKEN')
        retained_feedback = self._seed_feedback(
            self.acct_a, cutoff_feedback + timedelta(microseconds=1),
            'A492-RETAINED-FEEDBACK-TITLE', 'A492-RETAINED-BODY')
        foreign_feedback = self._seed_feedback(
            self.acct_b, cutoff_feedback - timedelta(days=100),
            'A492-B-FEEDBACK', 'A492-B-FEEDBACK-BODY')
        expired_doc = self._seed_document(
            self.acct_a, cutoff_doc, 'a492-expired-secret.csv',
            b'site_id,fuel_level_l\nA492-EXPIRED-DOC-CELL,100\n')
        retained_doc = self._seed_document(
            self.acct_a, cutoff_doc + timedelta(microseconds=1),
            'a492-retained-secret.csv',
            b'site_id,fuel_level_l\nA492-RETAINED-DOC-CELL,100\n')
        foreign_doc = self._seed_document(
            self.acct_b, cutoff_doc - timedelta(days=100), 'a492-b-secret.csv',
            b'site_id,fuel_level_l\nA492-B-DOC-CELL,100\n')

        before_a = self._snapshot(self.acct_a)
        before_b = self._snapshot(self.acct_b)
        plan = self._plan(self.acct_a)
        self.assertEqual(plan, self._plan(self.acct_a))
        self.assertEqual(self._snapshot(self.acct_a), before_a)
        self.assertEqual(self._snapshot(self.acct_b), before_b)
        self.assertIs(plan['dry_run'], True)
        self.assertEqual(plan['tenant_id'], self.acct_a['tenant_id'])
        self.assertEqual(plan['evaluated']['readings'], {
            'enabled': True, 'cutoff': self._iso(cutoff_read),
            'total': 5, 'expired': 3, 'retained': 2,
            'invalid_timestamp': 0, 'future_timestamp': 0,
            'timestamp_field': 'measured_at',
        })
        self.assertEqual(plan['evaluated']['feedback'], {
            'enabled': True, 'cutoff': self._iso(cutoff_feedback),
            'total': 2, 'expired': 1, 'retained': 1,
            'invalid_timestamp': 0, 'future_timestamp': 0,
            'timestamp_field': 'created_at',
        })
        self.assertEqual(plan['evaluated']['documents'], {
            'enabled': True, 'cutoff': self._iso(cutoff_doc),
            'total': 2, 'expired': 1, 'retained': 1,
            'invalid_timestamp': 0, 'future_timestamp': 0,
            'timestamp_field': 'created_at',
        })
        self.assertEqual(plan['counts'], {
            'planned_actions': 3, 'planned_records': 4,
            'by_category': {'readings': 2, 'feedback': 1, 'documents': 1},
            'deferred_records': 1, 'deferred_sites': 1,
        })
        action_targets = {
            (action['action'],
             action.get('site_id') or action.get('record_id')
             or action.get('upload_id'))
            for action in plan['actions']}
        self.assertEqual(action_targets, {
            ('delete_reading_site', shared_site),
            ('delete_feedback', expired_feedback['id']),
            ('delete_document_upload', expired_doc['upload_id']),
        })
        reading_action = next(
            action for action in plan['actions']
            if action['action'] == 'delete_reading_site')
        self.assertEqual(reading_action['record_count'], 2)
        self.assertEqual(len(plan['deferred']), 1)
        deferred = plan['deferred'][0]
        self.assertEqual(deferred['site_id'], 'a492-mixed-site')
        self.assertEqual(deferred['expired_count'], 1)
        self.assertEqual(deferred['retained_count'], 1)
        self.assertEqual(deferred['reason'],
                         'per_site_delete_only_partial_expiry')
        plan_text = json.dumps(plan, sort_keys=True)
        for marker in self._secret_content_markers(
                self.acct_b['tenant_id'], 'A492-B-FEEDBACK'):
            self.assertNotIn(marker, plan_text)

        # A foreign authenticated principal cannot execute this tenant's plan
        # and nothing changes before the owner executes.
        with self.assertRaises(retention.RetentionScopeError):
            self._execute(plan, self.acct_b)
        self.assertEqual(self._snapshot(self.acct_a), before_a)
        self.assertEqual(self._snapshot(self.acct_b), before_b)

        receipt = self._execute(plan, self.acct_a)
        self.assertEqual(receipt['status'], 'executed')
        self.assertEqual(receipt['deleted'], {
            'readings': 2, 'feedback': 1, 'documents': 1, 'total': 4})
        self.assertEqual(receipt['already_deleted'], {
            'readings': 0, 'feedback': 0, 'documents': 0, 'total': 0})
        self.assertEqual(receipt['deferred_records'], 1)
        self.assertEqual(receipt['deferred_sites'], 1)
        self.assertEqual(len(receipt['audit_events']), 1)

        # Exact cutoff records purged; cutoff + 1us, partial site and foreign
        # rows survive (including the foreign tenant's same site id).
        self.assertEqual(
            self.pilot.export_readings(self.acct_a['tenant_id'], shared_site), [])
        retained_rows = self.pilot.export_readings(
            self.acct_a['tenant_id'], 'a492-retained-site')
        self.assertEqual(len(retained_rows), 1)
        self.assertEqual(retained_rows[0]['measured_at'],
                         retained_reading['measured_at'])
        mixed_rows = self.pilot.export_readings(
            self.acct_a['tenant_id'], 'a492-mixed-site')
        self.assertEqual(len(mixed_rows), 2)
        self.assertIn(mixed_retained['measured_at'],
                      {row['measured_at'] for row in mixed_rows})
        foreign_rows = self.pilot.export_readings(
            self.acct_b['tenant_id'], shared_site)
        self.assertEqual(len(foreign_rows), 1)
        self.assertEqual(foreign_rows[0]['measured_at'],
                         foreign_same_site['measured_at'])
        self.assertIsNone(self.feedback.get_feedback(
            self.acct_a['tenant_id'], expired_feedback['id']))
        self.assertIsNotNone(self.feedback.get_feedback(
            self.acct_a['tenant_id'], retained_feedback['id']))
        self.assertIsNotNone(self.feedback.get_feedback(
            self.acct_b['tenant_id'], foreign_feedback['id']))
        self.assertIsNone(self.docs.get_upload(
            self.acct_a['tenant_id'], expired_doc['upload_id']))
        self.assertIsNotNone(self.docs.get_upload(
            self.acct_a['tenant_id'], retained_doc['upload_id']))
        self.assertIsNotNone(self.docs.get_upload(
            self.acct_b['tenant_id'], foreign_doc['upload_id']))

        after_b = self._snapshot(self.acct_b)
        self.assertEqual(after_b, before_b)
        after_a = self._snapshot(self.acct_a)
        self.assertEqual(after_a['feedback'], [retained_feedback['id']])
        self.assertEqual(after_a['documents'], [retained_doc['upload_id']])
        self.assertEqual(len(after_a['readings']), 3)
        self.assertGreater(len(after_a['pilot_audit']),
                           len(before_a['pilot_audit']))
        self.assertTrue(self.pilot.verify_audit_chain()['ok'])
        deletion_rows = [
            row for row in self.pilot.list_audit(
                self.acct_a['tenant_id'], limit=500)
            if row['action'] == 'data_deletion' and row['entity_id'] == shared_site]
        self.assertEqual(len(deletion_rows), 1)
        self.assertEqual(deletion_rows[0]['detail']['deleted_count'], 2)
        self.assertEqual([
            row for row in self.pilot.list_audit(
                self.acct_b['tenant_id'], limit=500)
            if row['action'] == 'data_deletion'], [])

        receipt_text = json.dumps(receipt, sort_keys=True)
        for marker in self._secret_content_markers():
            self.assertNotIn(marker, receipt_text)

    def test_category_selective_policy_skips_disabled_categories_and_has_no_default_purge(self):
        cutoff = self.now - timedelta(days=90)
        self._seed_reading(
            self.acct_a, 'a492-old-reading', self.now - timedelta(days=500))
        old_doc = self._seed_document(
            self.acct_a, self.now - timedelta(days=800), 'a492-old-doc.csv',
            b'site_id,fuel_level_l\nA492-OLD-DOC-CELL,100\n')
        expired_feedback = self._seed_feedback(
            self.acct_a, cutoff - timedelta(days=1),
            'A492-EXPIRED-FEEDBACK-TITLE', 'A492-FEEDBACK-LEAK-TOKEN')
        retained_feedback = self._seed_feedback(
            self.acct_a, cutoff + timedelta(days=1),
            'A492-RETAINED-FEEDBACK-TITLE', 'A492-RETAINED-BODY')
        foreign_feedback = self._seed_feedback(
            self.acct_b, cutoff - timedelta(days=10),
            'A492-B-FEEDBACK', 'A492-B-FEEDBACK-BODY')

        feedback_only = retention.RetentionPolicy(
            feedback_days=90, policy_id='a492-feedback-only')
        before_a = self._snapshot(self.acct_a)
        plan = self._plan(
            self.acct_a, feedback_only, pilot_store=None, document_store=None)
        self.assertEqual(self._snapshot(self.acct_a), before_a)
        self.assertEqual(plan['counts'], {
            'planned_actions': 1, 'planned_records': 1,
            'by_category': {'readings': 0, 'feedback': 1, 'documents': 0},
            'deferred_records': 0, 'deferred_sites': 0,
        })
        self.assertEqual(plan['evaluated']['readings'], {
            'enabled': False, 'cutoff': None, 'total': 0, 'expired': 0,
            'retained': 0, 'invalid_timestamp': 0, 'future_timestamp': 0,
            'timestamp_field': 'measured_at',
        })
        self.assertEqual(plan['evaluated']['documents'], {
            'enabled': False, 'cutoff': None, 'total': 0, 'expired': 0,
            'retained': 0, 'invalid_timestamp': 0, 'future_timestamp': 0,
            'timestamp_field': 'created_at',
        })
        self.assertEqual(plan['actions'], [{
            'action': 'delete_feedback', 'category': 'feedback',
            'tenant_id': self.acct_a['tenant_id'],
            'record_id': expired_feedback['id'],
        }])
        receipt = self._execute(
            plan, self.acct_a, pilot_store=None, document_store=None)
        self.assertEqual(receipt['status'], 'executed')
        self.assertEqual(receipt['deleted'], {
            'readings': 0, 'feedback': 1, 'documents': 0, 'total': 1})
        self.assertEqual(len(receipt['audit_events']), 1)
        self.assertIsNone(self.feedback.get_feedback(
            self.acct_a['tenant_id'], expired_feedback['id']))
        self.assertIsNotNone(self.feedback.get_feedback(
            self.acct_a['tenant_id'], retained_feedback['id']))
        self.assertIsNotNone(self.feedback.get_feedback(
            self.acct_b['tenant_id'], foreign_feedback['id']))
        self.assertEqual(len(self.pilot.export_readings(
            self.acct_a['tenant_id'], 'a492-old-reading')), 1)
        self.assertIsNotNone(self.docs.get_upload(
            self.acct_a['tenant_id'], old_doc['upload_id']))

        # Explicitly disabled policy is the default and deletes nothing even
        # when expired records exist and no stores are passed.
        disabled = retention.RetentionPolicy(policy_id='a492-disabled')
        before_a = self._snapshot(self.acct_a)
        before_b = self._snapshot(self.acct_b)
        disabled_plan = retention.build_retention_plan(
            self.acct_b['principal'], auth=self.auth, policy=disabled,
            now=self.now)
        self.assertEqual(disabled_plan['actions'], [])
        self.assertEqual(disabled_plan['counts'], {
            'planned_actions': 0, 'planned_records': 0,
            'by_category': {'readings': 0, 'feedback': 0, 'documents': 0},
            'deferred_records': 0, 'deferred_sites': 0,
        })
        self.assertTrue(all(
            not item['enabled']
            for item in disabled_plan['evaluated'].values()))
        disabled_receipt = retention.execute_retention_plan(
            disabled_plan, self.acct_b['principal'], auth=self.auth,
            now=self.now)
        self.assertEqual(disabled_receipt['status'], 'noop')
        self.assertIs(disabled_receipt['executed'], True)
        self.assertEqual(disabled_receipt['deleted']['total'], 0)
        self.assertEqual(disabled_receipt['audit_events'], [])
        self.assertEqual(self._snapshot(self.acct_a), before_a)
        self.assertEqual(self._snapshot(self.acct_b), before_b)

    def test_purge_is_idempotent_and_fresh_noop_does_not_write_duplicate_audit(self):
        policy = retention.RetentionPolicy(
            readings_days=30, feedback_days=90, documents_days=365,
            policy_id='a492-idempotent-policy')
        site_id = 'a492-idempotent-site'
        self._seed_reading(self.acct_a, site_id, self.now - timedelta(days=60))
        self._seed_reading(self.acct_a, site_id, self.now - timedelta(days=45))
        expired_feedback = self._seed_feedback(
            self.acct_a, self.now - timedelta(days=100),
            'A492-EXPIRED-FEEDBACK-TITLE', 'A492-FEEDBACK-LEAK-TOKEN')
        expired_doc = self._seed_document(
            self.acct_a, self.now - timedelta(days=400), 'a492-expired-secret.csv',
            b'site_id,fuel_level_l\nA492-EXPIRED-DOC-CELL,100\n')
        self._seed_reading(self.acct_b, site_id, self.now - timedelta(days=60))
        self._seed_feedback(
            self.acct_b, self.now - timedelta(days=100),
            'A492-B-FEEDBACK', 'A492-B-FEEDBACK-BODY')
        self._seed_document(
            self.acct_b, self.now - timedelta(days=400), 'a492-b-secret.csv',
            b'site_id,fuel_level_l\nA492-B-DOC-CELL,100\n')

        plan = self._plan(self.acct_a, policy)
        first = self._execute(plan, self.acct_a)
        self.assertEqual(first['status'], 'executed')
        self.assertEqual(first['deleted'], {
            'readings': 2, 'feedback': 1, 'documents': 1, 'total': 4})
        self.assertEqual(len(first['audit_events']), 1)
        stored = self.tenant_audit.append(
            self.acct_a['tenant_id'], self.acct_a['email'],
            'retention_deletion', detail=first['audit_events'][0])
        self.assertEqual(stored['action'], 'retention_deletion')
        self.assertTrue(self.tenant_audit.verify_chain()['ok'])
        tenant_audit_a = self.tenant_audit.query(
            self.acct_a['tenant_id'], action='retention_deletion')
        self.assertEqual(len(tenant_audit_a), 1)
        pilot_audit_a = self.pilot.list_audit(
            self.acct_a['tenant_id'], limit=500)
        before_b = self._snapshot(self.acct_b)

        replay = self._execute(plan, self.acct_a)
        self.assertEqual(replay['status'], 'already_applied')
        self.assertIs(replay['idempotent_replay'], True)
        self.assertEqual(replay['deleted'], {
            'readings': 0, 'feedback': 0, 'documents': 0, 'total': 0})
        self.assertEqual(replay['already_deleted'], {
            'readings': 2, 'feedback': 1, 'documents': 1, 'total': 4})
        self.assertEqual(replay['audit_events'], [])
        self.assertTrue(all(
            action['status'] == 'already_applied'
            for action in replay['actions']))
        self.assertEqual(len(self.tenant_audit.query(
            self.acct_a['tenant_id'], action='retention_deletion')), 1)
        self.assertEqual(
            self.pilot.list_audit(self.acct_a['tenant_id'], limit=500),
            pilot_audit_a)
        self.assertEqual(self._snapshot(self.acct_b), before_b)
        self.assertTrue(self.tenant_audit.verify_chain()['ok'])
        self.assertTrue(self.pilot.verify_audit_chain()['ok'])
        self.assertIsNone(self.feedback.get_feedback(
            self.acct_a['tenant_id'], expired_feedback['id']))
        self.assertIsNone(self.docs.get_upload(
            self.acct_a['tenant_id'], expired_doc['upload_id']))

        fresh = self._plan(self.acct_a, policy)
        self.assertEqual(fresh['actions'], [])
        self.assertEqual(fresh['counts']['planned_actions'], 0)
        self.assertEqual(fresh['counts']['planned_records'], 0)
        self.assertTrue(all(
            item['total'] == 0 for item in fresh['evaluated'].values()))
        noop = self._execute(fresh, self.acct_a)
        self.assertEqual(noop['status'], 'noop')
        self.assertIs(noop['idempotent_replay'], False)
        self.assertEqual(noop['deleted']['total'], 0)
        self.assertEqual(noop['audit_events'], [])
        self.assertEqual(len(self.tenant_audit.query(
            self.acct_a['tenant_id'], action='retention_deletion')), 1)
        self.assertEqual(
            self.pilot.list_audit(self.acct_a['tenant_id'], limit=500),
            pilot_audit_a)
        self.assertEqual(self._snapshot(self.acct_b), before_b)

    def test_audit_event_is_count_only_secret_free_and_tenant_scoped(self):
        site_id = 'a492-audit-site'
        self._seed_reading(self.acct_a, site_id, self.now - timedelta(days=60))
        self._seed_reading(self.acct_a, site_id, self.now - timedelta(days=50))
        expired_feedback = self._seed_feedback(
            self.acct_a, self.now - timedelta(days=100),
            'A492-EXPIRED-FEEDBACK-TITLE',
            'password=A492-FEEDBACK-PASSWORD-HINT token=A492-FEEDBACK-LEAK-TOKEN')
        expired_doc = self._seed_document(
            self.acct_a, self.now - timedelta(days=400), 'a492-expired-secret.csv',
            b'site_id,fuel_level_l\nA492-EXPIRED-DOC-CELL,100\n')
        retained_feedback = self._seed_feedback(
            self.acct_a, self.now - timedelta(days=10),
            'A492-RETAINED-FEEDBACK-TITLE', 'A492-RETAINED-BODY')
        retained_doc = self._seed_document(
            self.acct_a, self.now - timedelta(days=10), 'a492-retained-secret.csv',
            b'site_id,fuel_level_l\nA492-RETAINED-DOC-CELL,100\n')
        self._seed_feedback(
            self.acct_b, self.now - timedelta(days=100),
            'A492-B-FEEDBACK', 'A492-B-FEEDBACK-BODY')
        self._seed_document(
            self.acct_b, self.now - timedelta(days=400), 'a492-b-secret.csv',
            b'site_id,fuel_level_l\nA492-B-DOC-CELL,100\n')
        self._seed_reading(self.acct_b, site_id, self.now - timedelta(days=60))

        connection = sqlite3.connect(self.auth_path)
        try:
            password_hashes = [
                row[0] for row in connection.execute(
                    'SELECT password_hash FROM users')]
            token_hashes = [
                row[0] for row in connection.execute(
                    'SELECT token_hash FROM sessions')]
        finally:
            connection.close()
        secret_markers = self._secret_content_markers(
            *password_hashes, *token_hashes)

        plan = self._plan(self.acct_a)
        receipt = self._execute(plan, self.acct_a)
        self.assertEqual(len(receipt['audit_events']), 1)
        event = receipt['audit_events'][0]
        self.assertEqual(event, retention.build_retention_audit_event(plan, receipt))
        self.assertEqual(set(event), {
            'format', 'version', 'action', 'tenant_id', 'policy_id',
            'plan_sha256', 'executed_at', 'status', 'deleted',
            'already_deleted', 'planned_actions', 'planned_records',
            'deferred_records', 'deferred_sites', 'categories',
            'protected_categories', 'audit_retention',
            'includes_record_contents', 'includes_sensitive_values',
        })
        self.assertEqual(event['format'], retention.AUDIT_EVENT_FORMAT)
        self.assertEqual(event['version'], retention.AUDIT_EVENT_VERSION)
        self.assertEqual(event['action'], retention.AUDIT_ACTION)
        self.assertEqual(event['tenant_id'], self.acct_a['tenant_id'])
        self.assertEqual(event['policy_id'], self.policy.policy_id)
        self.assertEqual(event['plan_sha256'], plan['plan_sha256'])
        self.assertEqual(event['status'], 'executed')
        self.assertEqual(event['deleted'], {
            'readings': 2, 'feedback': 1, 'documents': 1, 'total': 4})
        self.assertEqual(event['already_deleted'], {
            'readings': 0, 'feedback': 0, 'documents': 0, 'total': 0})
        self.assertEqual(event['planned_actions'], 3)
        self.assertEqual(event['planned_records'], 4)
        self.assertEqual(event['deferred_records'], 0)
        self.assertEqual(event['deferred_sites'], 0)
        self.assertEqual(event['categories'], list(retention.RETENTION_CATEGORIES))
        self.assertEqual(event['protected_categories'],
                         list(retention.PROTECTED_CATEGORY_NAMES))
        self.assertEqual(event['audit_retention'], 'append_only_not_modified')
        self.assertIs(event['includes_record_contents'], False)
        self.assertIs(event['includes_sensitive_values'], False)

        event_text = json.dumps(event, sort_keys=True)
        event_excluded = secret_markers + (
            site_id, expired_feedback['id'], expired_doc['upload_id'],
            retained_feedback['id'], retained_doc['upload_id'],
            self.acct_b['tenant_id'],
            self.acct_a['email'], self.acct_b['email'],
        )
        for marker in event_excluded:
            self.assertNotIn(marker, event_text)
        plan_text = json.dumps(plan, sort_keys=True)
        receipt_text = json.dumps(receipt, sort_keys=True)
        for marker in secret_markers:
            self.assertNotIn(marker, plan_text)
            self.assertNotIn(marker, receipt_text)

        stored = self.tenant_audit.append(
            self.acct_a['tenant_id'], self.acct_a['email'],
            'retention_deletion', detail=event)
        self.assertEqual(stored['action'], 'retention_deletion')
        self.assertEqual(stored['tenant_id'], self.acct_a['tenant_id'])
        self.assertEqual(stored['detail'], event)
        self.assertTrue(self.tenant_audit.verify_chain()['ok'])
        own_rows = self.tenant_audit.query(
            self.acct_a['tenant_id'], action='retention_deletion')
        foreign_rows = self.tenant_audit.query(self.acct_b['tenant_id'])
        self.assertEqual(len(own_rows), 1)
        self.assertEqual(foreign_rows, [])
        # The stored row intentionally names the authenticated actor/tenant
        # (own-tenant audit attribution); all deleted content and foreign
        # values stay absent.
        audit_excluded = tuple(
            marker for marker in event_excluded
            if marker != self.acct_a['email'])
        audit_secret_markers = tuple(
            marker for marker in secret_markers
            if marker != self.acct_a['email'])
        for marker in audit_excluded:
            self.assertNotIn(marker, json.dumps(stored, sort_keys=True))
            self.assertNotIn(marker, json.dumps(own_rows, sort_keys=True))
        audit_text = json.dumps(
            [stored, *own_rows], sort_keys=True)
        self.assertNotIn(self.acct_b['tenant_id'], audit_text)
        self.assertNotIn(self.acct_b['email'], audit_text)
        for marker in audit_secret_markers:
            self.assertNotIn(marker, audit_text)
        self.assertEqual(stored['detail']['includes_record_contents'], False)
        self.assertEqual(stored['detail']['includes_sensitive_values'], False)

        # The actual records are gone; retained own and foreign records remain.
        self.assertEqual(self.pilot.export_readings(
            self.acct_a['tenant_id'], site_id), [])
        self.assertIsNone(self.feedback.get_feedback(
            self.acct_a['tenant_id'], expired_feedback['id']))
        self.assertIsNone(self.docs.get_upload(
            self.acct_a['tenant_id'], expired_doc['upload_id']))
        self.assertIsNotNone(self.feedback.get_feedback(
            self.acct_a['tenant_id'], retained_feedback['id']))
        self.assertIsNotNone(self.docs.get_upload(
            self.acct_a['tenant_id'], retained_doc['upload_id']))
        self.assertEqual(len(self.pilot.export_readings(
            self.acct_b['tenant_id'], site_id)), 1)
        self.assertEqual(self.feedback.list_feedback(
            self.acct_a['tenant_id'], limit=500)[0]['id'],
            retained_feedback['id'])
        self.assertIsNotNone(self.feedback.get_feedback(
            self.acct_b['tenant_id'],
            self.feedback.list_feedback(self.acct_b['tenant_id'], limit=500)[0]['id']))
        self.assertTrue(self.pilot.verify_audit_chain()['ok'])


if __name__ == '__main__':
    unittest.main()

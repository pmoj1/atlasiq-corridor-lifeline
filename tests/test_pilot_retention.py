"""Synthetic tests for tenant data-retention + deletion backend (A304).

Temp SQLite files and in-memory document registry only; no real customer data,
secrets, network, provider or deployment calls. Proves:
- explicit retention policy evaluation (no default deletion window) old vs new
  records, boundary, invalid/naive/missing timestamps, future timestamps and
  disabled categories;
- dry-run plan is read-only, deterministic, checksummed, tenant-scoped and
  lists protected audit/auth categories untouched;
- separate execute deletes only approved own-tenant records, keeps audit hash
  chain valid, keeps partial-expiry reading sites intact, and never touches a
  foreign tenant;
- audit-event payload is count-only/fixed-schema and contains no record/site/
  upload ids, feedback text, filenames, actor email, passwords, password hashes,
  session tokens or synthetic secret markers;
- idempotent re-run and no-op plans make no further changes/audit events;
- unauthenticated/forged/disabled principals, foreign or tampered plans,
  foreign store rows, missing stores, stale reading sites and unsupported
  in-memory feedback execution fail closed without deletion.
"""
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from corridor_lifeline import feedback_loop, pilot_document_ingestion, pilot_document_store
from corridor_lifeline import pilot_retention as retention
from corridor_lifeline.feedback_loop import FeedbackStore
from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.pilot_document_ingestion import DocumentIngestionService
from corridor_lifeline.pilot_document_store import PilotDocumentStore
from corridor_lifeline.tenant_audit import TenantAuditLog
from corridor_lifeline.tenant_auth import AuthError, TenantAuthStore


class _NoStoreAccess:
    """Fails if planning reaches a store before authentication passes."""

    def export_readings(self, *args, **kwargs):
        raise AssertionError('pilot store accessed before authentication')

    def list_feedback(self, *args, **kwargs):
        raise AssertionError('feedback store accessed before authentication')

    def list_uploads(self, *args, **kwargs):
        raise AssertionError('document store accessed before authentication')


class PilotRetentionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.auth_path = root / 'auth.sqlite3'
        self.pilot_path = root / 'pilot.sqlite3'
        self.auth = TenantAuthStore(self.auth_path, iterations=1000)
        self.addCleanup(self.auth.close)
        self.pilot = PilotStore(self.pilot_path)
        self.addCleanup(self.pilot.close)
        self.feedback = FeedbackStore(self.pilot_path)
        self.addCleanup(self.feedback.close)
        self.docs = PilotDocumentStore(self.pilot_path)
        self.addCleanup(self.docs.close)
        self.tenant_audit = TenantAuditLog(self.pilot_path)
        self.addCleanup(self.tenant_audit.close)
        self.acct_a = self._make_account('alpha')
        self.acct_b = self._make_account('bravo')
        self.now = datetime(2026, 12, 21, 12, 0, 0, tzinfo=timezone.utc)
        self.policy = retention.RetentionPolicy(
            readings_days=30, feedback_days=90, documents_days=365,
            policy_id='a304-synthetic-policy')

    def _make_account(self, label):
        password = f'Synthetic-A304-Password-{label}-7c2d'
        email = f'a304-{label}@example.invalid'
        tenant_id = self.auth.create_tenant(f'Synthetic A304 Tenant {label}')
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

    def _seed_feedback(self, acct, when, title, message, category='bug'):
        with patch.object(feedback_loop, '_stamp', return_value=self._iso(when)):
            return self.feedback.create_feedback(
                acct['tenant_id'],
                {'category': category, 'title': title, 'message': message},
                actor=acct['email'])

    def _seed_document(self, acct, when, filename, content):
        with patch.object(pilot_document_store, '_stamp', return_value=self._iso(when)):
            result = self.docs.ingest(
                acct['tenant_id'], filename, content, content_type='text/csv',
                actor=acct['email'])
        self.assertTrue(result['ok'], result)
        return result

    def _build(self, acct=None, **overrides):
        acct = acct or self.acct_a
        kwargs = {
            'auth': self.auth, 'policy': overrides.pop('policy', self.policy),
            'pilot_store': self.pilot, 'feedback_store': self.feedback,
            'document_store': self.docs, 'now': self.now,
        }
        kwargs.update(overrides)
        return retention.build_retention_plan(acct['principal'], **kwargs)

    def _execute(self, plan, acct=None, **overrides):
        acct = acct or self.acct_a
        kwargs = {
            'auth': self.auth, 'pilot_store': self.pilot,
            'feedback_store': self.feedback, 'document_store': self.docs,
            'now': self.now,
        }
        kwargs.update(overrides)
        return retention.execute_retention_plan(plan, acct['principal'], **kwargs)

    def _seed_default_tenant_data(self, acct, prefix):
        """Seed old+retained records across all three categories for one tenant."""
        old_site = f'{prefix}-old'
        mixed_site = f'{prefix}-mixed'
        new_site = f'{prefix}-new'
        self._seed_reading(acct, old_site, self.now - timedelta(days=60))
        self._seed_reading(acct, old_site, self.now - timedelta(days=45))
        self._seed_reading(acct, mixed_site, self.now - timedelta(days=60))
        self._seed_reading(acct, mixed_site, self.now - timedelta(days=10))
        self._seed_reading(acct, new_site, self.now - timedelta(days=5))
        old_feedback = self._seed_feedback(
            acct, self.now - timedelta(days=100),
            f'{prefix}-OLD-FEEDBACK-TITLE', f'{prefix}-OLD-FEEDBACK-MESSAGE')
        new_feedback = self._seed_feedback(
            acct, self.now - timedelta(days=20),
            f'{prefix}-NEW-FEEDBACK-TITLE', f'{prefix}-NEW-FEEDBACK-MESSAGE')
        old_doc = self._seed_document(
            acct, self.now - timedelta(days=400), f'{prefix}-old.csv',
            f'site_id,fuel_level_l\n{prefix}-OLD-CELL,100\n'.encode('utf-8'))
        new_doc = self._seed_document(
            acct, self.now - timedelta(days=30), f'{prefix}-new.csv',
            f'site_id,fuel_level_l\n{prefix}-NEW-CELL,100\n'.encode('utf-8'))
        return {
            'old_site': old_site, 'mixed_site': mixed_site, 'new_site': new_site,
            'old_feedback': old_feedback, 'new_feedback': new_feedback,
            'old_doc': old_doc, 'new_doc': new_doc,
        }

    def test_policy_evaluation_validation_and_disabled_default(self):
        default = retention.RetentionPolicy()
        self.assertEqual(default.enabled_categories(), ())
        self.assertIsNone(default.cutoff('feedback', self.now))
        self.assertEqual(default.to_dict(), {
            'policy_id': 'explicit-policy', 'readings_days': None,
            'feedback_days': None, 'documents_days': None,
        })
        for bad in (0, -1, True, 1.5, '30', 36501):
            with self.subTest(bad_days=bad):
                with self.assertRaises(retention.RetentionPolicyError):
                    retention.RetentionPolicy(feedback_days=bad)
        for bad_id in ('', 'Upper', 'has space', 'token=secret', 'x' * 65, None, 3):
            with self.subTest(bad_id=bad_id):
                with self.assertRaises(retention.RetentionPolicyError):
                    retention.RetentionPolicy(policy_id=bad_id)
        valid = retention.RetentionPolicy(feedback_days=90, policy_id='pilot-2026.1:a')
        self.assertEqual(valid.enabled_categories(), ('feedback',))
        self.assertEqual(valid.cutoff('feedback', self.now),
                         self.now - timedelta(days=90))

        records = [
            {'id': 'old', 'created_at': self._iso(self.now - timedelta(days=91))},
            {'id': 'boundary', 'created_at': self._iso(self.now - timedelta(days=90))},
            {'id': 'new', 'created_at': self._iso(self.now - timedelta(days=89))},
            {'id': 'invalid', 'created_at': 'not-a-timestamp'},
            {'id': 'naive', 'created_at': '2024-01-01T00:00:00'},
            {'id': 'missing'},
            {'id': 'future', 'created_at': self._iso(self.now + timedelta(days=1))},
        ]
        evaluated = retention.evaluate_retention_records(
            records, category='feedback', policy=valid, now=self.now)
        self.assertTrue(evaluated['enabled'])
        self.assertEqual(evaluated['cutoff'],
                         self._iso(self.now - timedelta(days=90)))
        self.assertEqual(evaluated['counts'], {
            'total': 7, 'expired': 2, 'retained': 5,
            'invalid_timestamp': 3, 'future_timestamp': 1,
        })
        by_id = {item['record_id']: item for item in evaluated['records']}
        self.assertTrue(by_id['old']['eligible'])
        self.assertTrue(by_id['boundary']['eligible'])
        self.assertEqual(by_id['boundary']['status'], 'expired')
        for record_id in ('new', 'invalid', 'naive', 'missing', 'future'):
            self.assertFalse(by_id[record_id]['eligible'])
            self.assertEqual(by_id[record_id]['status'], 'retained')
        self.assertEqual(by_id['invalid']['reason'], 'invalid_timestamp')
        self.assertEqual(by_id['future']['reason'], 'future_timestamp')
        self.assertEqual(by_id['new']['reason'], 'within_retention_window')

        disabled = retention.evaluate_retention_records(
            records, category='feedback', policy=default, now=self.now)
        self.assertFalse(disabled['enabled'])
        self.assertIsNone(disabled['cutoff'])
        self.assertEqual(disabled['counts'], {
            'total': 7, 'expired': 0, 'retained': 7,
            'invalid_timestamp': 0, 'future_timestamp': 0,
        })
        self.assertTrue(all(
            item['reason'] == 'policy_disabled' and not item['eligible']
            for item in disabled['records']))

        readings = retention.evaluate_retention_records(
            [{'id': 'r-old', 'measured_at': self._iso(self.now - timedelta(days=31))}],
            category='readings',
            policy=retention.RetentionPolicy(readings_days=30), now=self.now)
        self.assertEqual(readings['counts']['expired'], 1)
        for call in (
                lambda: retention.evaluate_retention_records(
                    records, category='unknown', policy=valid, now=self.now),
                lambda: retention.evaluate_retention_records(
                    records, category='feedback', policy={'feedback_days': 1},
                    now=self.now),
                lambda: retention.evaluate_retention_records(
                    records, category='feedback', policy=valid,
                    now=datetime(2026, 1, 1)),
                lambda: retention.evaluate_retention_records(
                    records, category='feedback', policy=valid,
                    now='2026-01-01T00:00:00'),
                lambda: retention.evaluate_retention_records(
                    [1], category='feedback', policy=valid, now=self.now),
                lambda: retention.evaluate_retention_records(
                    5, category='feedback', policy=valid, now=self.now)):
            with self.assertRaises(retention.RetentionPolicyError):
                call()

    def test_dry_run_plan_is_read_only_deterministic_and_tenant_isolated(self):
        data_a = self._seed_default_tenant_data(self.acct_a, 'a304-alpha')
        data_b = self._seed_default_tenant_data(self.acct_b, 'a304-bravo')
        # Add an invalid timestamp reading to prove it stays retained/deferred.
        invalid_site = 'a304-alpha-invalid'
        self._seed_reading(self.acct_a, invalid_site, 'not-a-timestamp')
        before = {
            'readings_a': len(self.pilot.export_readings(self.acct_a['tenant_id'])),
            'readings_b': len(self.pilot.export_readings(self.acct_b['tenant_id'])),
            'feedback_a': len(self.feedback.list_feedback(
                self.acct_a['tenant_id'], limit=500)),
            'feedback_b': len(self.feedback.list_feedback(
                self.acct_b['tenant_id'], limit=500)),
            'docs_a': self.docs.count_uploads(self.acct_a['tenant_id']),
            'docs_b': self.docs.count_uploads(self.acct_b['tenant_id']),
            'audit_a': len(self.pilot.list_audit(self.acct_a['tenant_id'], limit=500)),
            'audit_b': len(self.pilot.list_audit(self.acct_b['tenant_id'], limit=500)),
        }
        plan = self._build(self.acct_a)
        plan_again = self._build(self.acct_a)
        self.assertEqual(plan, plan_again)
        self.assertEqual(plan['format'], retention.PLAN_FORMAT)
        self.assertEqual(plan['version'], retention.PLAN_VERSION)
        self.assertIs(plan['dry_run'], True)
        self.assertEqual(plan['tenant_id'], self.acct_a['tenant_id'])
        self.assertEqual(plan['policy'], self.policy.to_dict())
        self.assertEqual(plan['generated_at'], '2026-12-21T12:00:00.000000+00:00')
        self.assertRegex(plan['plan_sha256'], r'^[0-9a-f]{64}$')
        self.assertEqual(plan['audit_retention'], 'append_only_not_modified')
        self.assertEqual(
            {item['category'] for item in plan['protected_categories']},
            {'pilot_audit', 'auth_audit', 'tenant_audit', 'accounts_sessions'})
        self.assertEqual(plan['evaluated']['readings'], {
            'enabled': True,
            'cutoff': self._iso(self.now - timedelta(days=30)),
            'total': 6, 'expired': 3, 'retained': 3,
            'invalid_timestamp': 1, 'future_timestamp': 0,
            'timestamp_field': 'measured_at',
        })
        self.assertEqual(plan['evaluated']['feedback'], {
            'enabled': True,
            'cutoff': self._iso(self.now - timedelta(days=90)),
            'total': 2, 'expired': 1, 'retained': 1,
            'invalid_timestamp': 0, 'future_timestamp': 0,
            'timestamp_field': 'created_at',
        })
        self.assertEqual(plan['evaluated']['documents'], {
            'enabled': True,
            'cutoff': self._iso(self.now - timedelta(days=365)),
            'total': 2, 'expired': 1, 'retained': 1,
            'invalid_timestamp': 0, 'future_timestamp': 0,
            'timestamp_field': 'created_at',
        })
        self.assertEqual(plan['counts'], {
            'planned_actions': 3,
            'planned_records': 4,
            'by_category': {'readings': 2, 'feedback': 1, 'documents': 1},
            'deferred_records': 1,
            'deferred_sites': 1,
        })
        self.assertEqual([a['action'] for a in plan['actions']], [
            'delete_document_upload', 'delete_feedback', 'delete_reading_site'])
        self.assertEqual(plan['actions'][0]['upload_id'],
                         data_a['old_doc']['upload_id'])
        self.assertEqual(plan['actions'][1]['record_id'],
                         data_a['old_feedback']['id'])
        old_ids = sorted(
            row['id'] for row in self.pilot.export_readings(
                self.acct_a['tenant_id'], data_a['old_site']))
        self.assertEqual(plan['actions'][2]['site_id'], data_a['old_site'])
        self.assertEqual(plan['actions'][2]['record_ids'], old_ids)
        self.assertEqual(plan['actions'][2]['record_count'], 2)
        self.assertEqual(len(plan['deferred']), 1)
        deferred = plan['deferred'][0]
        self.assertEqual(deferred['site_id'], data_a['mixed_site'])
        self.assertEqual(deferred['expired_count'], 1)
        self.assertEqual(deferred['retained_count'], 1)
        self.assertEqual(deferred['reason'], 'per_site_delete_only_partial_expiry')
        self.assertNotEqual(deferred['expired_record_ids'], old_ids)
        # No plan action for the partially expired mixed site, new site or invalid site.
        action_sites = {a.get('site_id') for a in plan['actions'] if a.get('site_id')}
        self.assertEqual(action_sites, {data_a['old_site']})

        # Dry-run made zero changes.
        self.assertEqual(len(self.pilot.export_readings(self.acct_a['tenant_id'])),
                         before['readings_a'])
        self.assertEqual(len(self.feedback.list_feedback(
            self.acct_a['tenant_id'], limit=500)), before['feedback_a'])
        self.assertEqual(self.docs.count_uploads(self.acct_a['tenant_id']),
                         before['docs_a'])
        self.assertEqual(len(self.pilot.list_audit(
            self.acct_a['tenant_id'], limit=500)), before['audit_a'])
        self.assertEqual(len(self.pilot.export_readings(self.acct_b['tenant_id'])),
                         before['readings_b'])
        self.assertEqual(len(self.feedback.list_feedback(
            self.acct_b['tenant_id'], limit=500)), before['feedback_b'])
        self.assertEqual(self.docs.count_uploads(self.acct_b['tenant_id']),
                         before['docs_b'])

        plan_text = json.dumps(plan, sort_keys=True)
        for marker in (
                self.acct_b['tenant_id'], self.acct_b['email'], 'a304-bravo-old',
                'a304-bravo-OLD-FEEDBACK-TITLE', 'a304-bravo-OLD-FEEDBACK-MESSAGE',
                'a304-bravo-old.csv', 'a304-bravo-OLD-CELL'):
            self.assertNotIn(marker, plan_text)
        for synthetic_content in (
                'a304-alpha-OLD-FEEDBACK-TITLE', 'a304-alpha-OLD-FEEDBACK-MESSAGE',
                'a304-alpha-OLD-CELL', 'a304-alpha-old.csv', 'a304-alpha-new.csv',
                self.acct_a['email']):
            self.assertNotIn(synthetic_content, plan_text)

        plan_b = self._build(self.acct_b)
        self.assertEqual(plan_b['tenant_id'], self.acct_b['tenant_id'])
        self.assertEqual(plan_b['counts']['planned_records'], 4)
        plan_b_text = json.dumps(plan_b, sort_keys=True)
        for marker in (
                self.acct_a['tenant_id'], self.acct_a['email'], 'a304-alpha-old',
                'a304-alpha-OLD-FEEDBACK-TITLE', 'a304-alpha-OLD-FEEDBACK-MESSAGE',
                'a304-alpha-old.csv', 'a304-alpha-OLD-CELL'):
            self.assertNotIn(marker, plan_b_text)

    def test_execute_deletes_only_eligible_rows_and_audit_event_has_no_secrets(self):
        data_a = self._seed_default_tenant_data(self.acct_a, 'a304-alpha')
        data_b = self._seed_default_tenant_data(self.acct_b, 'a304-bravo')
        secret_feedback = self._seed_feedback(
            self.acct_a, self.now - timedelta(days=120),
            'A304-ALPHA-SECRET-FEEDBACK-TITLE',
            'password=Synthetic-A304-Feedback-Secret-f3a9 token=NO-LEAK-TOKEN')
        secret_doc = self._seed_document(
            self.acct_a, self.now - timedelta(days=500), 'a304-alpha-secret.csv',
            b'site_id,fuel_level_l\nA304-SECRET-DOC-CELL,100\n')
        connection = sqlite3.connect(self.auth_path)
        try:
            password_hashes = [
                row[0] for row in connection.execute('SELECT password_hash FROM users')]
            token_hashes = [
                row[0] for row in connection.execute('SELECT token_hash FROM sessions')]
        finally:
            connection.close()
        b_before = {
            'readings': [r['id'] for r in self.pilot.export_readings(
                self.acct_b['tenant_id'])],
            'feedback': [f['id'] for f in self.feedback.list_feedback(
                self.acct_b['tenant_id'], limit=500)],
            'docs': self.docs.count_uploads(self.acct_b['tenant_id']),
        }
        plan = self._build(self.acct_a)
        receipt = self._execute(plan, now=self.now + timedelta(minutes=5))

        self.assertEqual(receipt['format'], retention.RECEIPT_FORMAT)
        self.assertEqual(receipt['version'], retention.RECEIPT_VERSION)
        self.assertEqual(receipt['tenant_id'], self.acct_a['tenant_id'])
        self.assertEqual(receipt['policy_id'], self.policy.policy_id)
        self.assertEqual(receipt['plan_sha256'], plan['plan_sha256'])
        self.assertEqual(receipt['executed_at'], '2026-12-21T12:05:00.000000+00:00')
        self.assertIs(receipt['dry_run'], False)
        self.assertIs(receipt['executed'], True)
        self.assertEqual(receipt['status'], 'executed')
        self.assertIs(receipt['idempotent_replay'], False)
        self.assertEqual(receipt['deleted'], {
            'readings': 2, 'feedback': 2, 'documents': 2, 'total': 6,
        })
        self.assertEqual(receipt['already_deleted'],
                         {'readings': 0, 'feedback': 0, 'documents': 0, 'total': 0})
        self.assertEqual(receipt['deferred_records'], 1)
        self.assertEqual(receipt['deferred_sites'], 1)
        self.assertEqual(len(receipt['actions']), 5)
        self.assertTrue(all(a['status'] == 'deleted' and a['deleted_count'] > 0
                            for a in receipt['actions']))
        self.assertEqual(len(receipt['audit_events']), 1)

        # Only own eligible records were deleted; retained/partial/foreign rows remain.
        self.assertEqual(self.pilot.export_readings(
            self.acct_a['tenant_id'], data_a['old_site']), [])
        self.assertEqual(len(self.pilot.export_readings(
            self.acct_a['tenant_id'], data_a['mixed_site'])), 2)
        self.assertEqual(len(self.pilot.export_readings(
            self.acct_a['tenant_id'], data_a['new_site'])), 1)
        self.assertIsNone(self.feedback.get_feedback(
            self.acct_a['tenant_id'], data_a['old_feedback']['id']))
        self.assertIsNone(self.feedback.get_feedback(
            self.acct_a['tenant_id'], secret_feedback['id']))
        self.assertIsNotNone(self.feedback.get_feedback(
            self.acct_a['tenant_id'], data_a['new_feedback']['id']))
        self.assertIsNone(self.docs.get_upload(
            self.acct_a['tenant_id'], data_a['old_doc']['upload_id']))
        self.assertIsNone(self.docs.get_upload(
            self.acct_a['tenant_id'], secret_doc['upload_id']))
        self.assertIsNotNone(self.docs.get_upload(
            self.acct_a['tenant_id'], data_a['new_doc']['upload_id']))
        self.assertEqual(self.docs.count_uploads(self.acct_a['tenant_id']), 1)
        self.assertEqual([r['id'] for r in self.pilot.export_readings(
            self.acct_b['tenant_id'])], b_before['readings'])
        self.assertEqual([f['id'] for f in self.feedback.list_feedback(
            self.acct_b['tenant_id'], limit=500)], b_before['feedback'])
        self.assertEqual(self.docs.count_uploads(self.acct_b['tenant_id']),
                         b_before['docs'])

        # Existing pilot_audit chain remains valid and deletion row was appended.
        self.assertTrue(self.pilot.verify_audit_chain()['ok'])
        audit_a = self.pilot.list_audit(self.acct_a['tenant_id'], limit=500)
        deletion_rows = [row for row in audit_a
                         if row['action'] == 'data_deletion'
                         and row['entity_id'] == data_a['old_site']]
        self.assertEqual(len(deletion_rows), 1)
        self.assertEqual(deletion_rows[0]['detail']['deleted_count'], 2)
        self.assertEqual([row for row in self.pilot.list_audit(
            self.acct_b['tenant_id'], limit=500)
            if row['action'] == 'data_deletion'], [])

        # Audit event is fixed-schema, count-only and free of ids/contents/secrets.
        event = receipt['audit_events'][0]
        self.assertEqual(event, retention.build_retention_audit_event(plan, receipt))
        self.assertEqual(event['format'], retention.AUDIT_EVENT_FORMAT)
        self.assertEqual(event['version'], retention.AUDIT_EVENT_VERSION)
        self.assertEqual(event['action'], retention.AUDIT_ACTION)
        self.assertEqual(event['tenant_id'], self.acct_a['tenant_id'])
        self.assertEqual(event['policy_id'], self.policy.policy_id)
        self.assertEqual(event['plan_sha256'], plan['plan_sha256'])
        self.assertEqual(event['status'], 'executed')
        self.assertEqual(event['deleted'], receipt['deleted'])
        self.assertEqual(event['already_deleted'], receipt['already_deleted'])
        self.assertEqual(event['protected_categories'],
                         list(retention.PROTECTED_CATEGORY_NAMES))
        self.assertIs(event['includes_record_contents'], False)
        self.assertIs(event['includes_sensitive_values'], False)
        self.assertEqual(event['audit_retention'], 'append_only_not_modified')
        event_text = json.dumps(event, sort_keys=True)
        receipt_text = json.dumps(receipt, sort_keys=True)
        plan_text = json.dumps(plan, sort_keys=True)
        sensitive_markers = [
            self.acct_a['password'], self.acct_b['password'],
            self.acct_a['token'], self.acct_b['token'],
            *password_hashes, *token_hashes,
            'Synthetic-A304-Feedback-Secret-f3a9', 'NO-LEAK-TOKEN',
            'A304-ALPHA-SECRET-FEEDBACK-TITLE', 'A304-SECRET-DOC-CELL',
            'a304-alpha-secret.csv', self.acct_a['email'], self.acct_b['email'],
            data_a['old_site'], data_a['mixed_site'], data_a['old_feedback']['id'],
            data_a['old_doc']['upload_id'], self.acct_b['tenant_id'],
            'a304-bravo-old', 'a304-bravo-OLD-FEEDBACK-TITLE',
            'a304-bravo-OLD-CELL',
        ]
        for marker in sensitive_markers:
            self.assertNotIn(marker, event_text)
        for marker in (
                'Synthetic-A304-Feedback-Secret-f3a9', 'NO-LEAK-TOKEN',
                'A304-ALPHA-SECRET-FEEDBACK-TITLE', 'A304-SECRET-DOC-CELL',
                'a304-alpha-secret.csv', self.acct_a['password'],
                self.acct_b['password'], self.acct_a['token'], self.acct_b['token'],
                *password_hashes, *token_hashes):
            self.assertNotIn(marker, receipt_text)
            self.assertNotIn(marker, plan_text)

        # The generated event is accepted by the existing append-only audit store.
        stored = self.tenant_audit.append(
            self.acct_a['tenant_id'], self.acct_a['email'], 'retention_deletion',
            detail=event)
        self.assertEqual(stored['action'], 'retention_deletion')
        self.assertTrue(self.tenant_audit.verify_chain()['ok'])
        stored_text = json.dumps(stored, sort_keys=True)
        for marker in sensitive_markers:
            if marker in (self.acct_a['tenant_id'], self.acct_a['email']):
                continue
            self.assertNotIn(marker, stored_text)

    def test_execute_is_idempotent_and_noop_plans_do_not_write_audit_events(self):
        self._seed_reading(self.acct_a, 'site-a-old', self.now - timedelta(days=60))
        self._seed_reading(self.acct_a, 'site-a-old', self.now - timedelta(days=40))
        old_feedback = self._seed_feedback(
            self.acct_a, self.now - timedelta(days=100), 'OLD', 'OLD')
        old_doc = self._seed_document(
            self.acct_a, self.now - timedelta(days=400), 'a304-old.csv',
            b'site_id,fuel_level_l\nOLD-CELL,100\n')
        self._seed_reading(self.acct_b, 'site-b-old', self.now - timedelta(days=60))
        self._seed_feedback(
            self.acct_b, self.now - timedelta(days=100), 'B-OLD', 'B-OLD')
        self._seed_document(
            self.acct_b, self.now - timedelta(days=400), 'b304-old.csv',
            b'site_id,fuel_level_l\nB-OLD-CELL,100\n')

        plan = self._build(self.acct_a)
        self.assertEqual(plan['counts']['planned_records'], 4)
        first = self._execute(plan)
        self.assertEqual(first['status'], 'executed')
        self.assertEqual(first['deleted']['total'], 4)
        self.assertEqual(len(first['audit_events']), 1)
        audit_count_after_first = len(self.pilot.list_audit(
            self.acct_a['tenant_id'], limit=500))
        self.assertEqual(self.pilot.export_readings(
            self.acct_a['tenant_id'], 'site-a-old'), [])
        self.assertIsNone(self.feedback.get_feedback(
            self.acct_a['tenant_id'], old_feedback['id']))
        self.assertIsNone(self.docs.get_upload(
            self.acct_a['tenant_id'], old_doc['upload_id']))

        second = self._execute(plan)
        self.assertEqual(second['status'], 'already_applied')
        self.assertEqual(second['tenant_id'], self.acct_a['tenant_id'])
        self.assertIs(second['idempotent_replay'], True)
        self.assertEqual(second['deleted'],
                         {'readings': 0, 'feedback': 0, 'documents': 0, 'total': 0})
        self.assertEqual(second['already_deleted'], {
            'readings': 2, 'feedback': 1, 'documents': 1, 'total': 4})
        self.assertTrue(all(a['status'] == 'already_applied'
                            for a in second['actions']))
        self.assertEqual(second['audit_events'], [])
        self.assertEqual(len(self.pilot.list_audit(
            self.acct_a['tenant_id'], limit=500)), audit_count_after_first)
        self.assertTrue(self.pilot.verify_audit_chain()['ok'])

        fresh = self._build(self.acct_a)
        self.assertEqual(fresh['actions'], [])
        self.assertEqual(fresh['counts']['planned_actions'], 0)
        self.assertEqual(fresh['counts']['planned_records'], 0)
        self.assertEqual(fresh['evaluated']['readings']['total'], 0)
        self.assertEqual(fresh['evaluated']['feedback']['total'], 0)
        self.assertEqual(fresh['evaluated']['documents']['total'], 0)
        noop = self._execute(fresh)
        self.assertEqual(noop['status'], 'noop')
        self.assertIs(noop['executed'], True)
        self.assertIs(noop['idempotent_replay'], False)
        self.assertEqual(noop['deleted']['total'], 0)
        self.assertEqual(noop['audit_events'], [])

        # Default disabled policy plans no actions even for old tenant B records.
        disabled_plan = self._build(
            self.acct_b, policy=retention.RetentionPolicy())
        self.assertTrue(disabled_plan['dry_run'])
        self.assertEqual(disabled_plan['actions'], [])
        self.assertEqual(disabled_plan['evaluated']['readings']['enabled'], False)
        self.assertEqual(disabled_plan['evaluated']['feedback']['total'], 0)
        disabled_receipt = self._execute(disabled_plan, self.acct_b)
        self.assertEqual(disabled_receipt['status'], 'noop')
        self.assertEqual(disabled_receipt['deleted']['total'], 0)
        self.assertEqual(len(self.pilot.export_readings(
            self.acct_b['tenant_id'], 'site-b-old')), 1)
        self.assertIsNotNone(self.feedback.get_feedback(
            self.acct_b['tenant_id'], self.feedback.list_feedback(
                self.acct_b['tenant_id'], limit=500)[0]['id']))
        self.assertEqual(self.docs.count_uploads(self.acct_b['tenant_id']), 1)

    def test_auth_scope_tamper_stale_and_missing_stores_fail_closed(self):
        data_a = self._seed_default_tenant_data(self.acct_a, 'a304-alpha')
        self._seed_default_tenant_data(self.acct_b, 'a304-bravo')
        blocked = _NoStoreAccess()
        for principal in (None, {}, 'bad-principal'):
            with self.assertRaises(AuthError):
                retention.build_retention_plan(
                    principal, auth=self.auth, policy=self.policy,
                    pilot_store=blocked, feedback_store=blocked,
                    document_store=blocked, now=self.now)
        forged = {**self.acct_b['principal'],
                  'tenant_id': self.acct_a['tenant_id']}
        with self.assertRaises(AuthError):
            retention.build_retention_plan(
                forged, auth=self.auth, policy=self.policy,
                pilot_store=blocked, feedback_store=blocked,
                document_store=blocked, now=self.now)

        plan = self._build(self.acct_a)
        before_a = {
            'readings': len(self.pilot.export_readings(self.acct_a['tenant_id'])),
            'feedback': len(self.feedback.list_feedback(
                self.acct_a['tenant_id'], limit=500)),
            'docs': self.docs.count_uploads(self.acct_a['tenant_id']),
        }
        before_b = {
            'readings': len(self.pilot.export_readings(self.acct_b['tenant_id'])),
            'feedback': len(self.feedback.list_feedback(
                self.acct_b['tenant_id'], limit=500)),
            'docs': self.docs.count_uploads(self.acct_b['tenant_id']),
        }

        def assert_unchanged():
            self.assertEqual(len(self.pilot.export_readings(
                self.acct_a['tenant_id'])), before_a['readings'])
            self.assertEqual(len(self.feedback.list_feedback(
                self.acct_a['tenant_id'], limit=500)), before_a['feedback'])
            self.assertEqual(self.docs.count_uploads(self.acct_a['tenant_id']),
                             before_a['docs'])
            self.assertEqual(len(self.pilot.export_readings(
                self.acct_b['tenant_id'])), before_b['readings'])
            self.assertEqual(len(self.feedback.list_feedback(
                self.acct_b['tenant_id'], limit=500)), before_b['feedback'])
            self.assertEqual(self.docs.count_uploads(self.acct_b['tenant_id']),
                             before_b['docs'])

        # Execute requires authentication; a different authenticated tenant
        # cannot execute another tenant's plan.
        with self.assertRaises(AuthError):
            retention.execute_retention_plan(
                plan, None, auth=self.auth, pilot_store=self.pilot,
                feedback_store=self.feedback, document_store=self.docs, now=self.now)
        with self.assertRaises(retention.RetentionScopeError):
            self._execute(plan, self.acct_b)
        assert_unchanged()

        # Tampered plan without/with recomputed digest is rejected.
        tampered = copy.deepcopy(plan)
        tampered['actions'][0]['upload_id'] = 'upl_tampered'
        with self.assertRaises(retention.RetentionPlanError):
            self._execute(tampered)
        tampered_tenant = copy.deepcopy(plan)
        tampered_tenant['tenant_id'] = self.acct_b['tenant_id']
        with self.assertRaises(retention.RetentionScopeError):
            self._execute(tampered_tenant)
        foreign = copy.deepcopy(plan)
        foreign['actions'].append({
            'action': 'delete_feedback', 'category': 'feedback',
            'tenant_id': self.acct_b['tenant_id'],
            'record_id': self.feedback.list_feedback(
                self.acct_b['tenant_id'], limit=500)[0]['id'],
        })
        foreign['counts']['planned_actions'] += 1
        foreign['counts']['planned_records'] += 1
        foreign['plan_sha256'] = retention._plan_digest(
            {key: value for key, value in foreign.items() if key != 'plan_sha256'})
        with self.assertRaises(retention.RetentionScopeError):
            self._execute(foreign)
        assert_unchanged()

        # Missing store prerequisites fail before any cross-store deletion.
        with self.assertRaises(retention.RetentionExecutionError):
            self._execute(plan, pilot_store=None)
        with self.assertRaises(retention.RetentionExecutionError):
            self._execute(plan, document_store=None)
        assert_unchanged()

        # A reading added to a planned site after dry-run makes the plan stale
        # and aborts before feedback/document/reading deletion.
        self._seed_reading(self.acct_a, data_a['old_site'], self.now - timedelta(days=1))
        with self.assertRaises(retention.RetentionPlanStale):
            self._execute(plan)
        self.assertEqual(len(self.pilot.export_readings(
            self.acct_a['tenant_id'], data_a['old_site'])), 3)
        self.assertIsNotNone(self.feedback.get_feedback(
            self.acct_a['tenant_id'], data_a['old_feedback']['id']))
        self.assertIsNotNone(self.docs.get_upload(
            self.acct_a['tenant_id'], data_a['old_doc']['upload_id']))
        self.assertEqual(len(self.feedback.list_feedback(
            self.acct_b['tenant_id'], limit=500)), before_b['feedback'])

        # Disabled user cannot build a plan or execute a fresh one.
        self.auth.disable_user(self.acct_a['tenant_id'], self.acct_a['email'])
        with self.assertRaises(AuthError):
            self._build(self.acct_a)
        with self.assertRaises(AuthError):
            self._execute(plan)

    def test_foreign_or_unscoped_store_rows_and_unknown_records_are_refused(self):
        self._seed_reading(self.acct_a, 'site-a-new', self.now - timedelta(days=5))
        self._seed_feedback(
            self.acct_a, self.now - timedelta(days=10), 'A-NEW', 'A-NEW')
        self._seed_document(
            self.acct_a, self.now - timedelta(days=10), 'a-new.csv',
            b'site_id,fuel_level_l\nA-NEW-CELL,100\n')
        foreign_reading = {
            'tenant_id': self.acct_b['tenant_id'], 'id': 'rd_foreign',
            'site_id': 'foreign-site', 'measured_at': self._iso(self.now),
        }
        original_readings = self.pilot.export_readings
        with patch.object(
                self.pilot, 'export_readings',
                side_effect=lambda *a, **k: list(original_readings(*a, **k)) + [foreign_reading]):
            with self.assertRaises(retention.RetentionScopeError) as caught:
                self._build(self.acct_a, policy=retention.RetentionPolicy(readings_days=30))
        self.assertNotIn(self.acct_b['tenant_id'], str(caught.exception))

        unscoped_reading = {'id': 'rd_unscoped', 'site_id': 'x',
                            'measured_at': self._iso(self.now)}
        with patch.object(
                self.pilot, 'export_readings',
                side_effect=lambda *a, **k: list(original_readings(*a, **k)) + [unscoped_reading]):
            with self.assertRaises(retention.RetentionScopeError):
                self._build(self.acct_a, policy=retention.RetentionPolicy(readings_days=30))

        original_feedback = self.feedback.list_feedback
        foreign_feedback = {
            'tenant_id': self.acct_b['tenant_id'], 'id': 'fb_foreign',
            'created_at': self._iso(self.now),
        }
        with patch.object(
                self.feedback, 'list_feedback',
                side_effect=lambda *a, **k: list(original_feedback(*a, **k)) + [foreign_feedback]):
            with self.assertRaises(retention.RetentionScopeError):
                self._build(self.acct_a, policy=retention.RetentionPolicy(feedback_days=90))

        original_docs = self.docs.list_uploads
        foreign_doc = {
            'tenant_id': self.acct_b['tenant_id'], 'upload_id': 'upl_foreign',
            'created_at': self._iso(self.now),
        }
        with patch.object(
                self.docs, 'list_uploads',
                side_effect=lambda *a, **k: list(original_docs(*a, **k)) + [foreign_doc]):
            with self.assertRaises(retention.RetentionScopeError):
                self._build(self.acct_a, policy=retention.RetentionPolicy(documents_days=365))

        # Invalid-timestamp records are retained, never eligible for deletion.
        with patch.object(
                self.pilot, 'export_readings',
                return_value=[{
                    'tenant_id': self.acct_a['tenant_id'], 'id': 'rd_bad_time',
                    'measured_at': 'bad', 'site_id': 'site-x'}]):
            plan = self._build(
                self.acct_a, policy=retention.RetentionPolicy(readings_days=1))
            self.assertEqual(plan['actions'], [])
            self.assertEqual(plan['evaluated']['readings']['invalid_timestamp'], 1)

    def test_pagination_in_memory_documents_and_feedback_memory_execution_edge(self):
        # Pagination beyond patch PAGE_SIZE=2 for feedback and durable documents.
        for index in range(3):
            self._seed_feedback(
                self.acct_a, self.now - timedelta(days=100 + index),
                f'A304-PAGE-FEEDBACK-{index}', f'A304-PAGE-MESSAGE-{index}')
            self._seed_document(
                self.acct_a, self.now - timedelta(days=400 + index),
                f'a304-page-{index}.csv',
                f'site_id,fuel_level_l\nA304-PAGE-CELL-{index},100\n'.encode('utf-8'))
            self._seed_reading(
                self.acct_a, f'a304-page-site-{index}',
                self.now - timedelta(days=60 + index))
        with patch.object(retention, 'PAGE_SIZE', 2):
            first = self._build(self.acct_a)
            second = self._build(self.acct_a)
        self.assertEqual(first, second)
        self.assertEqual(first['evaluated']['feedback']['expired'], 3)
        self.assertEqual(first['evaluated']['documents']['expired'], 3)
        self.assertEqual(first['counts']['by_category'], {
            'readings': 3, 'feedback': 3, 'documents': 3})
        self.assertEqual(len(first['actions']), 9)
        receipt = self._execute(first)
        self.assertEqual(receipt['deleted']['total'], 9)
        self.assertEqual(self.feedback.list_feedback(
            self.acct_a['tenant_id'], limit=500), [])
        self.assertEqual(self.docs.count_uploads(self.acct_a['tenant_id']), 0)
        self.assertEqual(self.pilot.export_readings(self.acct_a['tenant_id']), [])
        self.assertEqual(self._execute(first)['status'], 'already_applied')

        # In-memory DocumentIngestionService is supported for plan + delete.
        memory_docs = DocumentIngestionService()
        old = self.now - timedelta(days=400)
        new = self.now - timedelta(days=10)
        with patch.object(pilot_document_ingestion, '_utc_now',
                          return_value=self._iso(old)):
            old_result = memory_docs.ingest(
                self.acct_a['tenant_id'], 'mem-old.csv',
                b'site_id,fuel_level_l\nMEM-OLD,100\n',
                content_type='text/csv', actor=self.acct_a['email'])
            foreign_result = memory_docs.ingest(
                self.acct_b['tenant_id'], 'mem-b-foreign.csv',
                b'site_id,fuel_level_l\nMEM-B,100\n',
                content_type='text/csv', actor=self.acct_b['email'])
        with patch.object(pilot_document_ingestion, '_utc_now',
                          return_value=self._iso(new)):
            new_result = memory_docs.ingest(
                self.acct_a['tenant_id'], 'mem-new.csv',
                b'site_id,fuel_level_l\nMEM-NEW,100\n',
                content_type='text/csv', actor=self.acct_a['email'])
        self.assertTrue(old_result['ok'] and new_result['ok'] and foreign_result['ok'])
        doc_plan = self._build(
            self.acct_a, document_store=memory_docs,
            policy=retention.RetentionPolicy(documents_days=365))
        self.assertEqual(len(doc_plan['actions']), 1)
        self.assertEqual(doc_plan['actions'][0]['upload_id'],
                         old_result['upload_id'])
        doc_receipt = self._execute(doc_plan, document_store=memory_docs)
        self.assertEqual(doc_receipt['deleted']['documents'], 1)
        remaining = memory_docs.list_uploads(self.acct_a['tenant_id'])
        self.assertEqual([item['upload_id'] for item in remaining],
                         [new_result['upload_id']])
        self.assertEqual(len(memory_docs.list_uploads(self.acct_b['tenant_id'])), 1)
        self.assertEqual(
            self._execute(doc_plan, document_store=memory_docs)['status'],
            'already_applied')

        # FeedbackStore(':memory:') dry-run works, execute fails closed without deletion.
        memory_feedback = FeedbackStore(':memory:')
        with patch.object(feedback_loop, '_stamp',
                          return_value=self._iso(self.now - timedelta(days=100))):
            stored = memory_feedback.create_feedback(
                self.acct_a['tenant_id'],
                {'category': 'bug', 'title': 'MEM-FB', 'message': 'MEM-FB-MESSAGE'},
                actor=self.acct_a['email'])
        mem_plan = self._build(
            self.acct_a, feedback_store=memory_feedback,
            policy=retention.RetentionPolicy(feedback_days=90))
        self.assertEqual(mem_plan['actions'][0]['record_id'], stored['id'])
        with self.assertRaises(retention.RetentionExecutionError):
            retention.execute_retention_plan(
                mem_plan, self.acct_a['principal'], auth=self.auth,
                feedback_store=memory_feedback, now=self.now)
        self.assertIsNotNone(memory_feedback.get_feedback(
            self.acct_a['tenant_id'], stored['id']))

    def test_audit_event_sanitizes_secret_like_plan_text_and_rejects_mismatch(self):
        self._seed_reading(self.acct_a, 'a304-safe-site', self.now - timedelta(days=60))
        plan = self._build(
            self.acct_a, policy=retention.RetentionPolicy(readings_days=30))
        receipt = self._execute(plan)
        event = retention.build_retention_audit_event(plan, receipt)
        self.assertIn(plan['tenant_id'], event['tenant_id'])
        crafted_plan = copy.deepcopy(plan)
        crafted_plan['tenant_id'] = 'tenant password=LEAK-TOKEN'
        crafted_plan['policy'] = {'policy_id': 'token=LEAK-POLICY'}
        crafted_receipt = copy.deepcopy(receipt)
        crafted_receipt['tenant_id'] = crafted_plan['tenant_id']
        crafted_event = retention.build_retention_audit_event(
            crafted_plan, crafted_receipt)
        crafted_text = json.dumps(crafted_event, sort_keys=True)
        self.assertNotIn('LEAK-TOKEN', crafted_text)
        self.assertNotIn('LEAK-POLICY', crafted_text)
        self.assertIn(retention.REDACTED, crafted_text)

        mismatch_receipt = copy.deepcopy(receipt)
        mismatch_receipt['tenant_id'] = self.acct_b['tenant_id']
        with self.assertRaises(retention.RetentionScopeError):
            retention.build_retention_audit_event(plan, mismatch_receipt)
        bad_status = copy.deepcopy(receipt)
        bad_status['status'] = 'weird'
        with self.assertRaises(retention.RetentionPlanError):
            retention.build_retention_audit_event(plan, bad_status)
        with self.assertRaises(retention.RetentionPlanError):
            retention.build_retention_audit_event({}, receipt)


if __name__ == '__main__':
    unittest.main()

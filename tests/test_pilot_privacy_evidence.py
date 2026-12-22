"""A450 deterministic synthetic tests for pilot privacy evidence backend.

Only synthetic temp SQLite fixtures, synthetic actors/labels/reasons and an
injected fixed clock are used. No real people, customers, emails, secrets,
network, provider calls or deployment actions are involved. Tests prove
tenant-scoped composition of existing deletion/export/retention/consent/audit/
legal-hold primitives, deterministic counts/states/timestamps, labelled
unavailable gaps (never invented zeros), redaction of personal data values and
fixed secret-free errors.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

from corridor_lifeline import pilot_privacy_evidence as pe
from corridor_lifeline.pilot_consent_registry import PilotConsentRegistry
from corridor_lifeline.pilot_deletion_requests import PilotDeletionRequestStore
from corridor_lifeline.pilot_export_requests import PilotExportRequestRegistry
from corridor_lifeline.pilot_legal_holds import PilotLegalHoldStore
from corridor_lifeline.pilot_retention import RetentionPolicy
from corridor_lifeline.tenant_audit import TenantAuditLog

BASE = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
BASE_TS = BASE.timestamp()
TENANT_A = 'ten_privacy_alpha_450'
TENANT_B = 'ten_privacy_bravo_450'

SENTINEL_ACTOR_A = 'sentinel_actor_alpha_7a4c'
SENTINEL_ACTOR_B = 'sentinel_actor_bravo_9b5d'
SENTINEL_REASON_A = 'sentinel reason alpha 7a4c'
SENTINEL_REASON_B = 'sentinel reason bravo 9b5d'
SENTINEL_DOC_A = 'privacy_notice_alpha_7a4c'
SENTINEL_DOC_B = 'privacy_notice_bravo_9b5d'
SENTINEL_VERSION_A = 'sentinel_version_alpha_7a4c'
SENTINEL_VERSION_B = 'sentinel_version_bravo_9b5d'
SENTINEL_USER_A = 'sentinel_user_alpha_7a4c'
SENTINEL_USER_B = 'sentinel_user_bravo_9b5d'
SENTINEL_RESOURCE_A = 'sentinel_resource_alpha_7a4c'
SENTINEL_RESOURCE_B = 'sentinel_resource_bravo_9b5d'
SENTINEL_ACK_A = 'ack_sentinel_alpha_7a4c'
SENTINEL_ACK_B = 'ack_sentinel_bravo_9b5d'
SENTINEL_REQ_A = 'req_sentinel_alpha_7a4c'
SENTINEL_REQ_B = 'req_sentinel_bravo_9b5d'
SENTINEL_HOLD_A = 'hold_sentinel_alpha_7a4c'
SENTINEL_HOLD_B = 'hold_sentinel_bravo_9b5d'
SENTINEL_DETAIL_A = 'detail-sentinel-alpha-7a4c'
SENTINEL_DETAIL_B = 'detail-sentinel-bravo-9b5d'
SENTINEL_EMAIL_A = 'sentinel.person.alpha@example.invalid'
SENTINEL_EMAIL_B = 'sentinel.person.bravo@example.invalid'
ALL_SENTINELS = (
    SENTINEL_ACTOR_A, SENTINEL_ACTOR_B, SENTINEL_REASON_A, SENTINEL_REASON_B,
    SENTINEL_DOC_A, SENTINEL_DOC_B, SENTINEL_VERSION_A, SENTINEL_VERSION_B,
    SENTINEL_USER_A, SENTINEL_USER_B, SENTINEL_RESOURCE_A, SENTINEL_RESOURCE_B,
    SENTINEL_ACK_A, SENTINEL_ACK_B, SENTINEL_REQ_A, SENTINEL_REQ_B,
    SENTINEL_HOLD_A, SENTINEL_HOLD_B, SENTINEL_DETAIL_A, SENTINEL_DETAIL_B,
    SENTINEL_EMAIL_A, SENTINEL_EMAIL_B,
)
FORBIDDEN_OUTPUT_KEYS = {
    'actor', 'requested_by', 'approved_by', 'denied_by', 'cancelled_by',
    'ready_by', 'reviewer', 'reason', 'detail', 'entity_id', 'hold_id',
    'resource_id', 'actor_id', 'acknowledgement_id', 'withdrawal_id',
    'document_type', 'document_version', 'current_version', 'request_id',
    'id', 'email', 'password',
    'secret', 'token', 'path', 'filename', 'note', 'notes', 'description',
}


class PrivacyEvidenceFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / 'pilot.sqlite3')
        self.clock = [BASE_TS]
        clock = lambda: self.clock[0]
        self.deletion = PilotDeletionRequestStore(self.path, now=clock)
        self.export = PilotExportRequestRegistry(self.path, now=clock)
        self.consent = PilotConsentRegistry(self.path, now=clock)
        self.audit = TenantAuditLog(self.path, now=clock)
        self.holds = PilotLegalHoldStore(self.path, now=clock)
        for store in (self.deletion, self.export, self.consent, self.audit,
                      self.holds):
            self.addCleanup(store.close)

    def seed_tenant(self, tenant, suffix, base=BASE):
        """Seed deterministic synthetic records for one tenant; unique sentinels."""
        if suffix == 'A':
            actor, reason, doc = SENTINEL_ACTOR_A, SENTINEL_REASON_A, SENTINEL_DOC_A
            version, user = SENTINEL_VERSION_A, SENTINEL_USER_A
            resource, ack_id, hold_id = (
                SENTINEL_RESOURCE_A, SENTINEL_ACK_A, SENTINEL_HOLD_A)
            detail, email = SENTINEL_DETAIL_A, SENTINEL_EMAIL_A
            req_prefix = 'req_a450_alpha_'
        else:
            actor, reason, doc = SENTINEL_ACTOR_B, SENTINEL_REASON_B, SENTINEL_DOC_B
            version, user = SENTINEL_VERSION_B, SENTINEL_USER_B
            resource, ack_id, hold_id = (
                SENTINEL_RESOURCE_B, SENTINEL_ACK_B, SENTINEL_HOLD_B)
            detail, email = SENTINEL_DETAIL_B, SENTINEL_EMAIL_B
            req_prefix = 'req_a450_bravo_'

        # Deletion requests: pending+hold, approved unscheduled, approved open
        # window eligible, denied. 4 total, events 9.
        r1 = self.deletion.submit_request(
            tenant, categories=['readings'], reason=reason, actor=actor,
            request_id=req_prefix + '1', now=base)
        self.deletion.place_legal_hold(
            tenant, r1['request_id'], actor=actor, reason=reason, now=base)
        r2 = self.deletion.submit_request(
            tenant, categories=['feedback', 'documents'], reason=reason,
            actor=email, request_id=req_prefix + '2', now=base)
        self.deletion.approve_request(
            tenant, r2['request_id'], actor=actor, now=base)
        r3 = self.deletion.submit_request(
            tenant, categories=['readings'], reason=reason, actor=actor,
            request_id=req_prefix + '3', now=base)
        self.deletion.approve_request(
            tenant, r3['request_id'], actor=actor, now=base)
        self.deletion.schedule_execution_window(
            tenant, r3['request_id'], actor=actor,
            window_start=(base - timedelta(hours=1)).isoformat(),
            window_end=(base + timedelta(hours=1)).isoformat(), now=base)
        r4 = self.deletion.submit_request(
            tenant, categories=['readings'], reason=reason, actor=actor,
            request_id=req_prefix + '4', now=base)
        self.deletion.deny_request(
            tenant, r4['request_id'], actor=actor, reason=reason, now=base)

        # Export requests: requested, approved, ready, cancelled. 4 total.
        e1 = self.export.request_export(
            tenant, requested_by=actor, datasets=['readings'],
            duration_seconds=3600)
        e2 = self.export.request_export(
            tenant, requested_by=actor, datasets=['feedback', 'audit'],
            duration_seconds=3600)
        self.export.approve_request(tenant, e2['request_id'], approver=email)
        e3 = self.export.request_export(
            tenant, requested_by=actor, datasets=['documents'],
            duration_seconds=3600)
        self.export.approve_request(tenant, e3['request_id'], approver=actor + 'x')
        self.export.mark_ready(tenant, e3['request_id'], actor=actor + 'y')
        e4 = self.export.request_export(
            tenant, requested_by=actor, datasets=['readings', 'documents'],
            duration_seconds=3600)
        self.export.cancel_request(tenant, e4['request_id'], actor=actor)
        del e1

        # Consent: 1 document, 2 versions, 3 acks -> active 1, superseded 1,
        # withdrawn 1; 1 withdrawal.
        self.consent.register_document(
            tenant, doc, version, actor_role='admin', actor_id=user,
            at=base)
        self.consent.acknowledge(
            tenant, doc, version, 'member', user, acknowledgement_id=ack_id,
            at=base)
        new_version = version + '_v2'
        self.consent.register_document(
            tenant, doc, new_version, actor_role='admin', actor_id=user,
            at=base + timedelta(minutes=1))
        ack2 = self.consent.acknowledge(
            tenant, doc, new_version, 'member', email,
            at=base + timedelta(minutes=2))
        self.consent.acknowledge(
            tenant, doc, new_version, 'admin', actor,
            at=base + timedelta(minutes=3))
        self.consent.withdraw_acknowledgement(
            tenant, ack2['acknowledgement_id'], actor_role='member',
            actor_id=email, reason=reason, at=base + timedelta(minutes=4))

        # Tenant audit rows: four actions, no raw values in summary.
        for action, offset in (
                ('login_succeeded', 0), ('data_import', 1),
                ('login_succeeded', 2), ('feedback_status_changed', 3)):
            self.audit.append(
                tenant, email, action, entity_id=detail,
                detail={'note': detail, 'email': email, 'nested': [detail]})
            self.clock[0] = base.timestamp() + offset
        self.clock[0] = base.timestamp()

        # Legal holds: one active + one released, 3 audit rows.
        self.holds.place_hold(
            tenant, scope='site', reason_code='litigation',
            role='legal_admin', resource_id=resource, actor=actor,
            hold_id=hold_id, at=base)
        hold2 = self.holds.place_hold(
            tenant, scope='readings', reason_code='external_audit',
            role='compliance_officer', resource_id=resource + '_2',
            actor=actor, hold_id=hold_id + '_2', at=base)
        self.holds.release_hold(
            tenant, hold2['hold']['hold_id'], role='legal_admin',
            confirm=hold2['hold']['hold_id'], actor=actor,
            at=base + timedelta(minutes=5))

    def builder(self, **overrides):
        options = {
            'deletion_requests': self.deletion,
            'export_requests': self.export,
            'consent_registry': self.consent,
            'tenant_audit': self.audit,
            'legal_holds': self.holds,
        }
        options.update(overrides)
        return pe.PilotPrivacyEvidenceBuilder(**options)

    def retention_policy(self):
        return RetentionPolicy(readings_days=30, feedback_days=10,
                               documents_days=5, policy_id='synthetic-a450-policy')

    def retention_records(self, suffix='A'):
        prefix = 'reading_' + suffix + '_'
        return {
            'readings': [
                {'id': prefix + 'expired', 'measured_at': '2026-11-01T00:00:00Z'},
                {'id': prefix + 'retained', 'measured_at': '2026-12-01T00:00:00Z'},
                {'id': prefix + 'invalid', 'measured_at': 'not-a-date'},
                {'id': prefix + 'future', 'measured_at': '2027-01-01T00:00:00Z'},
            ],
            'feedback': [
                {'id': 'feedback_' + suffix + '_expired',
                 'created_at': '2026-12-01T00:00:00Z'},
                {'id': 'feedback_' + suffix + '_retained',
                 'created_at': '2026-12-20T00:00:00Z'},
            ],
            'documents': [
                {'id': 'document_' + suffix + '_expired',
                 'created_at': '2026-12-01T00:00:00Z'},
                {'id': 'document_' + suffix + '_retained',
                 'created_at': '2026-12-20T00:00:00Z'},
            ],
        }

    def all_keys(self, value):
        if isinstance(value, dict):
            for key, item in value.items():
                yield key
                yield from self.all_keys(item)
        elif isinstance(value, list):
            for item in value:
                yield from self.all_keys(item)

    def assert_redacted(self, summary):
        blob = json.dumps(summary, sort_keys=True)
        for sentinel in ALL_SENTINELS:
            self.assertNotIn(sentinel, blob)
        self.assertNotIn('@example.invalid', blob)
        self.assertNotRegex(blob, r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
        for key in self.all_keys(summary):
            self.assertNotIn(key, FORBIDDEN_OUTPUT_KEYS)


class PrivacyEvidenceSummaryTests(PrivacyEvidenceFixture):
    def test_full_summary_counts_states_timestamps_and_redaction(self):
        self.seed_tenant(TENANT_A, 'A')
        summary = self.builder(
            retention_policy=self.retention_policy(),
            retention_records=self.retention_records('A'),
        ).build(TENANT_A, now=BASE)

        self.assertEqual(summary['format'], pe.EVIDENCE_FORMAT)
        self.assertEqual(summary['version'], pe.EVIDENCE_VERSION)
        self.assertEqual(summary['tenant_id'], TENANT_A)
        self.assertEqual(summary['generated_at'],
                         '2026-12-22T12:00:00.000000+00:00')
        self.assertTrue(summary['deterministic'])
        self.assertFalse(summary['redaction']['personal_data_values_included'])
        self.assertFalse(summary['redaction']['identifiers_included'])
        self.assertEqual(summary['honesty']['external_calls'], 0)
        self.assertIn('NOT YET READY FOR PILOTS', summary['honesty']['notice'])
        self.assertEqual(set(summary['sections']), {
            'deletion_requests', 'export_requests', 'retention', 'consent',
            'audit', 'legal_holds'})

        deletion = summary['sections']['deletion_requests']
        self.assertTrue(deletion['available'])
        self.assertIsNone(deletion['gap'])
        self.assertEqual(deletion['total'], 4)
        self.assertEqual(deletion['states'],
                         {'pending': 1, 'approved': 2, 'denied': 1})
        self.assertEqual(deletion['categories'],
                         {'readings': 3, 'feedback': 1, 'documents': 1})
        self.assertEqual(deletion['legal_hold_active'], 1)
        self.assertEqual(deletion['events']['total'], 9)
        self.assertEqual(deletion['events']['states'], {
            'submitted': 4, 'approved': 2, 'denied': 1,
            'execution_window_scheduled': 1, 'legal_hold_placed': 1,
            'legal_hold_released': 0})
        self.assertEqual(deletion['execution']['eligible'], 1)
        self.assertEqual(deletion['execution']['window_states'],
                         {'unscheduled': 3, 'before_window': 0, 'open': 1,
                          'closed': 0})
        self.assertEqual(deletion['timestamps']['earliest'],
                         '2026-12-22T12:00:00.000000+00:00')

        export = summary['sections']['export_requests']
        self.assertTrue(export['available'])
        self.assertEqual(export['total'], 4)
        self.assertEqual(export['states'], {
            'requested': 1, 'approved': 1, 'ready': 1, 'expired': 0,
            'cancelled': 1})
        self.assertEqual(export['datasets'], {
            'readings': 2, 'feedback': 1, 'documents': 2, 'audit': 1})
        self.assertEqual(export['events']['total'], 8)
        self.assertEqual(export['events']['states'],
                         {'requested': 4, 'approved': 2, 'ready': 1,
                          'cancelled': 1})

        retention = summary['sections']['retention']
        self.assertTrue(retention['available'])
        self.assertTrue(retention['aggregate']['complete'])
        self.assertEqual(retention['aggregate']['available_categories'],
                         ['readings', 'feedback', 'documents'])
        self.assertEqual(retention['aggregate']['unavailable_categories'], [])
        self.assertEqual(retention['policy']['retention_days'], {
            'readings': 30, 'feedback': 10, 'documents': 5})
        self.assertEqual(retention['categories']['readings']['states'], {
            'expired': 1, 'retained': 3, 'invalid_timestamp': 1,
            'future_timestamp': 1})
        self.assertEqual(retention['categories']['feedback']['total'], 2)
        self.assertEqual(retention['categories']['feedback']['states'], {
            'expired': 1, 'retained': 1, 'invalid_timestamp': 0,
            'future_timestamp': 0})
        self.assertEqual(retention['categories']['documents']['states'], {
            'expired': 1, 'retained': 1, 'invalid_timestamp': 0,
            'future_timestamp': 0})
        self.assertEqual(retention['aggregate']['totals'], {
            'total': 8, 'expired': 3, 'retained': 5,
            'invalid_timestamp': 1, 'future_timestamp': 1})
        for sentinel in ('reading_A_expired', 'feedback_A_retained',
                         'document_A_expired'):
            self.assertNotIn(sentinel, json.dumps(summary))

        consent = summary['sections']['consent']
        self.assertTrue(consent['available'])
        self.assertEqual(consent['documents'],
                         {'total': 1, 'versions_total': 2})
        self.assertEqual(consent['acknowledgements']['total'], 3)
        self.assertEqual(consent['acknowledgements']['states'],
                         {'active': 1, 'superseded': 1, 'withdrawn': 1})
        self.assertEqual(consent['withdrawals']['total'], 1)
        self.assertEqual(consent['timestamps']['latest'],
                         '2026-12-22T12:04:00.000000+00:00')

        audit = summary['sections']['audit']
        self.assertTrue(audit['available'])
        self.assertEqual(audit['total'], 4)
        self.assertEqual(audit['states'], {
            'data_import': 1, 'feedback_status_changed': 1,
            'login_succeeded': 2})
        self.assertFalse(audit['integrity']['available'])
        self.assertEqual(audit['integrity']['gap'], pe.AUDIT_INTEGRITY_GAP)
        self.assertIn(pe.AUDIT_INTEGRITY_GAP,
                      [gap['gap'] for gap in summary['gaps']])

        holds = summary['sections']['legal_holds']
        self.assertTrue(holds['available'])
        self.assertEqual(holds['total'], 2)
        self.assertEqual(holds['states'], {'active': 1, 'released': 1})
        self.assertEqual(holds['scopes']['site'], 1)
        self.assertEqual(holds['scopes']['readings'], 1)
        self.assertEqual(holds['reasons']['litigation'], 1)
        self.assertEqual(holds['reasons']['external_audit'], 1)
        self.assertEqual(holds['events']['total'], 3)
        self.assertEqual(holds['events']['states'],
                         {'hold_placed': 2, 'hold_released': 1})

        self.assertEqual([gap['section'] for gap in summary['gaps']], ['audit'])
        self.assert_redacted(summary)
        # JSON serialisable and deterministic.
        encoded = json.dumps(summary, sort_keys=True, allow_nan=False)
        second = self.builder(
            retention_policy=self.retention_policy(),
            retention_records=self.retention_records('A'),
        ).build(TENANT_A, now=BASE)
        self.assertEqual(encoded, json.dumps(second, sort_keys=True,
                                             allow_nan=False))

    def test_tenant_isolation_same_ids_and_different_data(self):
        # Same explicit deletion request id in both tenants; separate states.
        self.seed_tenant(TENANT_A, 'A')
        self.seed_tenant(TENANT_B, 'B')
        shared_id = 'req_shared_450'
        for tenant, reason, actor, now in (
                (TENANT_A, SENTINEL_REASON_A, SENTINEL_ACTOR_A, BASE),
                (TENANT_B, SENTINEL_REASON_B, SENTINEL_ACTOR_B, BASE)):
            self.deletion.submit_request(
                tenant, categories=['readings'], reason=reason, actor=actor,
                request_id=shared_id, now=now)
        self.deletion.approve_request(
            TENANT_B, shared_id, actor=SENTINEL_ACTOR_B, now=BASE)

        summary_a = self.builder(
            retention_policy=self.retention_policy(),
            retention_records=self.retention_records('A')).build(
            TENANT_A, now=BASE)
        summary_b = self.builder(
            retention_policy=self.retention_policy(),
            retention_records=self.retention_records('B')).build(
            TENANT_B, now=BASE)
        self.assertEqual(summary_a['sections']['deletion_requests']['total'], 5)
        self.assertEqual(summary_a['sections']['deletion_requests']['states'],
                         {'pending': 2, 'approved': 2, 'denied': 1})
        self.assertEqual(summary_b['sections']['deletion_requests']['total'], 5)
        self.assertEqual(summary_b['sections']['deletion_requests']['states'],
                         {'pending': 1, 'approved': 3, 'denied': 1})
        self.assertEqual(summary_a['sections']['export_requests']['total'], 4)
        self.assertEqual(summary_b['sections']['export_requests']['total'], 4)
        self.assertEqual(summary_a['sections']['consent']['acknowledgements']['total'], 3)
        self.assertEqual(summary_b['sections']['consent']['acknowledgements']['total'], 3)
        self.assertNotIn('_b_', json.dumps(summary_a))
        self.assertNotIn(SENTINEL_ACTOR_B, json.dumps(summary_a))
        self.assertNotIn(SENTINEL_ACTOR_A, json.dumps(summary_b))
        for sentinel in (SENTINEL_REASON_B, SENTINEL_DOC_B, SENTINEL_EMAIL_B):
            self.assertNotIn(sentinel, json.dumps(summary_a))
        for sentinel in (SENTINEL_REASON_A, SENTINEL_DOC_A, SENTINEL_EMAIL_A):
            self.assertNotIn(sentinel, json.dumps(summary_b))
        self.assert_redacted(summary_a)
        self.assert_redacted(summary_b)

    def test_retention_partial_and_disabled_policy_categories(self):
        records = self.retention_records('A')
        records.pop('documents')
        builder = self.builder(
            retention_policy=RetentionPolicy(
                readings_days=30, feedback_days=10, documents_days=None,
                policy_id='partial-policy'),
            retention_records=records)
        summary = builder.build(TENANT_A, now=BASE)
        retention = summary['sections']['retention']
        self.assertTrue(retention['available'])
        self.assertEqual(retention['aggregate']['available_categories'],
                         ['readings', 'feedback'])
        self.assertEqual(retention['aggregate']['unavailable_categories'],
                         ['documents'])
        self.assertFalse(retention['aggregate']['complete'])
        self.assertEqual(retention['categories']['documents']['available'], False)
        self.assertEqual(retention['categories']['documents']['gap'],
                         'retention_records_not_supplied')
        self.assertIsNone(retention['categories']['documents']['total'])
        self.assertIn({'section': 'retention', 'category': 'documents',
                       'state': 'unavailable',
                       'gap': 'retention_records_not_supplied'},
                      summary['gaps'])
        # Empty supplied records (not missing) are a real evaluated zero.
        summary_zero = self.builder(
            retention_policy=RetentionPolicy(
                readings_days=None, feedback_days=None, documents_days=None),
            retention_records={'readings': [], 'feedback': [],
                               'documents': []}).build(TENANT_A, now=BASE)
        zero_retention = summary_zero['sections']['retention']
        self.assertTrue(zero_retention['aggregate']['complete'])
        self.assertEqual(zero_retention['categories']['readings']['states'], {
            'expired': 0, 'retained': 0, 'invalid_timestamp': 0,
            'future_timestamp': 0})
        self.assertEqual(zero_retention['aggregate']['totals'], {
            'total': 0, 'expired': 0, 'retained': 0,
            'invalid_timestamp': 0, 'future_timestamp': 0})

    def test_missing_primitives_are_unavailable_gaps_not_invented(self):
        summary = pe.build_privacy_evidence(TENANT_A, now=BASE)
        self.assertFalse(summary['sections']['deletion_requests']['available'])
        self.assertIsNone(summary['sections']['deletion_requests']['total'])
        self.assertIsNone(summary['sections']['deletion_requests']['states'])
        self.assertFalse(summary['sections']['export_requests']['available'])
        self.assertIsNone(summary['sections']['export_requests']['total'])
        self.assertFalse(summary['sections']['retention']['available'])
        self.assertIsNone(summary['sections']['retention']['aggregate']['totals'])
        self.assertFalse(summary['sections']['consent']['available'])
        self.assertIsNone(summary['sections']['consent']['total'])
        self.assertFalse(summary['sections']['audit']['available'])
        self.assertIsNone(summary['sections']['audit']['total'])
        self.assertFalse(summary['sections']['legal_holds']['available'])
        self.assertIsNone(summary['sections']['legal_holds']['total'])
        labels = {gap['gap'] for gap in summary['gaps']}
        self.assertEqual(labels, {
            'deletion_request_store_not_configured',
            'export_request_store_not_configured',
            'retention_policy_not_configured',
            'consent_registry_not_configured',
            'tenant_audit_log_not_configured',
            'legal_hold_store_not_configured',
            pe.AUDIT_INTEGRITY_GAP,
        })
        for gap in summary['gaps']:
            self.assertEqual(gap['state'], 'unavailable')
        self.assert_redacted(summary)

    def test_callable_now_and_errors_are_fixed_secret_free(self):
        # Callable clock returns a fixed aware datetime.
        builder = pe.PilotPrivacyEvidenceBuilder(now=lambda: BASE)
        first = builder.build(TENANT_A)
        second = pe.build_privacy_evidence(TENANT_A, now=BASE)
        self.assertEqual(json.dumps(first, sort_keys=True),
                         json.dumps(second, sort_keys=True))

        secret_sentinel = 'secret-alert-7a4c-9b5d'
        invalid_secret_tenant = 'tenant-secret=7a4c'
        invalid_tenants = (
            None, '', '   ', 'tenant with space', 'tenant\nline',
            'x' * 201, 123, True, invalid_secret_tenant,
            f'{TENANT_A}?token={secret_sentinel}',
        )
        for bad in invalid_tenants:
            with self.subTest(bad=type(bad).__name__):
                with self.assertRaises(pe.PrivacyEvidenceValidationError) as ctx:
                    pe.build_privacy_evidence(bad, now=BASE)
                self.assertNotIn(secret_sentinel, str(ctx.exception))
                self.assertEqual(str(ctx.exception),
                                 'A valid tenant_id is required')

        bad_now = (
            datetime(2026, 12, 22, 12, 0, 0),  # naive
            'not-a-timestamp', None if False else object(), float('nan'),
            float('inf'), True,
        )
        for value in bad_now:
            with self.subTest(now_type=type(value).__name__):
                with self.assertRaises(pe.PrivacyEvidenceValidationError) as ctx:
                    pe.build_privacy_evidence(TENANT_A, now=value)
                self.assertNotIn(secret_sentinel, str(ctx.exception))
                self.assertEqual(str(ctx.exception),
                                 'Evidence time must be a timezone-aware timestamp')

        def bad_clock():
            raise RuntimeError(secret_sentinel)

        with self.assertRaises(pe.PrivacyEvidenceValidationError) as ctx:
            pe.build_privacy_evidence(TENANT_A, now=bad_clock)
        self.assertNotIn(secret_sentinel, str(ctx.exception))

        for bad_policy in ('policy', 123, {'readings_days': 1}):
            with self.assertRaises(pe.PrivacyEvidenceValidationError) as ctx:
                pe.PilotPrivacyEvidenceBuilder(retention_policy=bad_policy)
            self.assertNotIn(secret_sentinel, str(ctx.exception))
        with self.assertRaises(pe.PrivacyEvidenceValidationError) as ctx:
            pe.PilotPrivacyEvidenceBuilder(
                retention_records=['not', 'a', 'mapping'])
        self.assertEqual(str(ctx.exception),
                         'retention_records must be a mapping')
        with self.assertRaises(pe.PrivacyEvidenceValidationError) as ctx:
            pe.PilotPrivacyEvidenceBuilder(deletion_requests=object())
        self.assertEqual(str(ctx.exception),
                         'deletion_requests primitive is invalid')

        class BadStore:
            def list_requests(self, *args, **kwargs):
                raise RuntimeError(secret_sentinel)

        bad = pe.PilotPrivacyEvidenceBuilder(deletion_requests=BadStore())
        with self.assertRaises(pe.PrivacyEvidenceStorageError) as ctx:
            bad.build(TENANT_A, now=BASE)
        self.assertEqual(str(ctx.exception),
                         'Privacy evidence primitive storage unavailable')
        self.assertNotIn(secret_sentinel, str(ctx.exception))
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(ctx.exception.code,
                         'privacy_evidence_storage_unavailable')

        # Invalid retention records are wrapped with fixed validation wording
        # and never expose a record value/sentinel.
        with self.assertRaises(pe.PrivacyEvidenceValidationError) as ctx:
            pe.build_privacy_evidence(
                TENANT_A,
                retention_policy=RetentionPolicy(readings_days=30),
                retention_records={'readings': [secret_sentinel]},
                now=BASE)
        self.assertEqual(str(ctx.exception),
                         'Retention evidence input is invalid')
        self.assertNotIn(secret_sentinel, str(ctx.exception))

    def test_module_imports_are_existing_primitives_and_no_raw_writes_network(self):
        source = Path(pe.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[-1])
        for expected in ('pilot_consent_registry', 'pilot_deletion_requests',
                         'pilot_export_requests', 'pilot_legal_holds',
                         'pilot_retention', 'tenant_audit'):
            self.assertIn(expected, imported)
        for forbidden in ('sqlite3', 'socket', 'http', 'urllib', 'requests',
                          'subprocess', 'smtplib', 'openai'):
            self.assertNotIn(forbidden, imported)
        # No raw SQL/private connection access or write calls in the composer.
        for marker in ('.execute(', 'INSERT ', 'UPDATE ', 'DELETE ',
                       'commit(', '_db'):
            self.assertNotIn(marker, source)
        self.assertIn('NOT YET READY FOR PILOTS', pe.__doc__)
        self.assertIn('personal data values', pe.__doc__.lower())


if __name__ == '__main__':
    unittest.main()

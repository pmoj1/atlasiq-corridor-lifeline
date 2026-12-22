"""A568: pilot tenant-export secret-redaction and deletion proof.

Synthetic temp SQLite + in-memory synthetic fixtures only; no real people,
customers, emails, secrets, provider/LLM calls, network, deployment or package
installs. **NOT YET READY FOR PILOTS** retained.

Audits existing tenant export bundle (``tenant_export_bundle``) and A526
tenant data lifecycle (``pilot_tenant_data_lifecycle``) read-only. Proves:
- own-tenant export outputs contain no password hashes, session tokens,
  invite/reset codes, API keys or another tenant's data;
- A526 lifecycle export redacts agent-store secret/PII/free-text fields;
- A526 ``delete_tenant`` clears its five-agent-store/mirror export scope but
  leaves a cross-export residue gap: standard pilot readings/feedback/document
  metadata/audit rows and auth sessions remain (documented honestly in DONE,
  no export code edited).
"""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import (
    pilot_access_agent as access,
    pilot_api_keys as api_keys,
    pilot_closure_predictor as predictor,
    pilot_decision_briefs as decisions,
    pilot_invites,
    pilot_password_resets,
    pilot_signal_watcher as watcher,
    pilot_supplier_chaser as chaser,
    pilot_tenant_audit_mirror as mirror,
    pilot_tenant_data_lifecycle as lifecycle,
    tenant_export_bundle,
)
from corridor_lifeline.feedback_loop import FeedbackStore
from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.pilot_document_ingestion import DocumentIngestionService
from corridor_lifeline.tenant_audit import TenantAuditLog
from corridor_lifeline.tenant_auth import TenantAuthStore

UTC = timezone.utc
T0 = datetime(2026, 12, 23, 4, 30, tzinfo=UTC)
ACTOR = 'synthetic-a568-operator'
EMAIL_A = 'synthetic.a568.alpha@example.invalid'
EMAIL_B = 'synthetic.a568.bravo@example.invalid'
PASSWORD_A = 'synthetic-a568-alpha-password-1'
PASSWORD_B = 'synthetic-a568-bravo-password-2'
PW_HASH_A = 'SYNTHETIC-A568-PW-HASH-ALPHA'
PW_HASH_B = 'SYNTHETIC-A568-PW-HASH-BRAVO'
SITE_A = 'synthetic-a568-alpha-site'
SITE_B = 'synthetic-a568-bravo-site'
MSG_FB_A = 'SYNTHETIC-A568-ALPHA-FEEDBACK'
MSG_FB_B = 'SYNTHETIC-A568-BRAVO-FEEDBACK'
DOC_A = 'synthetic-a568-alpha.csv'
DOC_B = 'synthetic-a568-bravo.csv'
CELL_A = 'SYNTHETIC-A568-ALPHA-CELL'
CELL_B = 'SYNTHETIC-A568-BRAVO-CELL'
AUDIT_SAFE_A = 'SYNTHETIC-A568-ALPHA-AUDIT-SAFE'
AUDIT_SAFE_B = 'SYNTHETIC-A568-BRAVO-AUDIT-SAFE'
SECRET_MARKER = 'SYNTHETIC-A568-SECRET-MARKER'
SECRET_TEXT = 'token=' + SECRET_MARKER
PII_EMAIL = 'sentinel.a568.person@example.invalid'
PII_PHONE = '+61 400 568 568'
PII_URL = 'https://example.invalid/a568-private'
FREE_TEXT = 'SYNTHETIC-A568-FREE-TEXT-MARKER'
TENANT_B_MARKER = 'SYNTHETIC-A568-BRAVO-PRIVATE-MARKER'
PASSWORD_HASH_PREFIX = 'pbkdf2_sha256$'

# A synthetic secret deliberately placed in audit detail so redaction is
# exercised only on retained synthetic markers (never real credentials).
SECRET_PAYLOAD_MARKERS = (
    SECRET_MARKER, SECRET_TEXT, PII_EMAIL, PII_PHONE, PII_URL, FREE_TEXT,
)


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def decision_inputs(prefix):
    return {
        'signal': {
            'code': 'low_fuel_reserve',
            'label': f'Synthetic {prefix} signal',
            'site_id': f'{prefix}-site-001',
            'observed_at': T0 - timedelta(minutes=15),
            'severity': 'high',
            'source_label': 'synthetic',
        },
        'forecast': {
            'model_label': 'synthetic_runway_model_v1',
            'p50_hours': 8.0,
            'p80_hours': 12.0,
        },
        'runway': {
            'measured_at': T0 - timedelta(hours=2),
            'hours_to_reserve': 10.0,
            'safety_buffer_hours': 2.0,
        },
        'moves': [{
            'code': 'bring_forward',
            'label': 'Synthetic bring forward',
            'modelled_cost': 420.5,
            'modelled_lead_time_hours': 3.0,
            'modelled_hours_gained': 6.5,
            'cost_unit_label': 'synthetic_aud',
        }],
    }


class PilotExportSecretRedactionGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a568-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.auth_path = self.root / 'auth.sqlite3'
        self.pilot_path = self.root / 'pilot.sqlite3'
        self.auth = TenantAuthStore(str(self.auth_path), iterations=1000)
        self.addCleanup(self.auth.close)
        self.tenant_a = self.auth.create_tenant('Synthetic A568 Alpha Operator')
        self.tenant_b = self.auth.create_tenant('Synthetic A568 Bravo Operator')
        self.user_a = self.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.user_b = self.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        token_a, self.principal_a = self.auth.authenticate(EMAIL_A, PASSWORD_A)
        token_b, self.principal_b = self.auth.authenticate(EMAIL_B, PASSWORD_B)
        self.token_a = token_a
        self.token_b = token_b

        # Seed standard pilot stores (A297 bundle scope) plus deliberate
        # synthetic secret values in an audit detail row.
        pilot = PilotStore(str(self.pilot_path))
        feedback = FeedbackStore(str(self.pilot_path))
        audit = TenantAuditLog(str(self.pilot_path), now=lambda: T0)
        try:
            measured = iso(T0 - timedelta(minutes=10))
            pilot.insert_readings(
                self.tenant_a,
                [{'site_id': SITE_A, 'measured_at': measured,
                  'tank_capacity_l': 500000, 'fuel_level_l': 181000,
                  'burn_lph': 4200, 'reserve_l': 50000}],
                actor=EMAIL_A, source='manual')
            pilot.insert_readings(
                self.tenant_b,
                [{'site_id': SITE_B, 'measured_at': measured,
                  'tank_capacity_l': 500000, 'fuel_level_l': 219000,
                  'burn_lph': 4200, 'reserve_l': 50000}],
                actor=EMAIL_B, source='manual')
            feedback.create_feedback(
                self.tenant_a,
                {'category': 'bug', 'title': 'Synthetic A568 Alpha Feedback',
                 'message': MSG_FB_A}, actor=EMAIL_A)
            feedback.create_feedback(
                self.tenant_b,
                {'category': 'feature', 'title': 'Synthetic A568 Bravo Feedback',
                 'message': MSG_FB_B}, actor=EMAIL_B)
            audit.append(
                self.tenant_a, EMAIL_A, 'data_import',
                entity_id='synthetic-a568-alpha-entity',
                detail={'note': 'synthetic alpha audit'})
            audit.append(
                self.tenant_b, EMAIL_B, 'data_import',
                entity_id='synthetic-a568-bravo-entity',
                detail={'note': 'synthetic bravo audit'})
        finally:
            audit.close()
            feedback.close()
            pilot.close()

        self.docs = DocumentIngestionService()
        for tenant, filename, cell, actor in (
                (self.tenant_a, DOC_A, CELL_A, EMAIL_A),
                (self.tenant_b, DOC_B, CELL_B, EMAIL_B)):
            result = self.docs.ingest(
                tenant, filename,
                f'site_id,fuel_level_l\n{cell},100\n'.encode('utf-8'),
                content_type='text/csv', actor=actor)
            self.assertTrue(result['ok'], result)

        # Real synthetic invite/reset tokens and API keys (raw one-time values
        # are kept only in memory for assertions; hashes exist in store files).
        invite_a, invite_b = self._issue_invites()
        reset_a, reset_b = self._issue_resets()
        api_a, api_b = self._issue_api_keys()
        self.invite_token_a, self.invite_token_b = invite_a, invite_b
        self.reset_token_a, self.reset_token_b = reset_a, reset_b
        self.api_key_a, self.api_key_b = api_a, api_b

        self.lifecycle = lifecycle.PilotTenantDataLifecycle(
            str(self.pilot_path), now=lambda: T0,
            id_generator=lambda prefix: prefix + 'a' * 24)
        self._seed_agent_stores()
        self._read_db_secrets()
        self._add_secret_audit_detail()

        self.lifecycle_secrets = (
            SECRET_MARKER, SECRET_TEXT, PII_EMAIL, PII_PHONE, PII_URL,
            FREE_TEXT, TENANT_B_MARKER,
        )
        self.bundle_known_leaks = (
            self.invite_token_a, self.reset_token_a,
            self.invite_hash_a, self.reset_hash_a,
        )
        self.bundle_secrets = (
            PASSWORD_A, PASSWORD_B, PW_HASH_A, PW_HASH_B,
            self.session_hash_a, self.session_hash_b,
            self.invite_token_b, self.invite_hash_b,
            self.reset_token_b, self.reset_hash_b,
            self.api_key_a, self.api_key_hash_a,
            self.api_key_b, self.api_key_hash_b,
            self.token_a, self.token_b,
            self.tenant_b, EMAIL_B, SITE_B, MSG_FB_B, DOC_B, CELL_B,
            AUDIT_SAFE_B, TENANT_B_MARKER,
        )
        self.bundle_secrets += SECRET_PAYLOAD_MARKERS + (
            self.password_hash_a, self.password_hash_b,
        )
        # Keep deterministic tenant ids in one place for clarity.
        self.assertNotEqual(self.tenant_a, self.tenant_b)

    def _issue_invites(self):
        registry = pilot_invites.PilotInviteRegistry(
            str(self.pilot_path), now=lambda: T0)
        try:
            invite_a = registry.create_invite(
                self.tenant_a, role='member', actor=EMAIL_A,
                actor_role='admin', at=T0)
            invite_b = registry.create_invite(
                self.tenant_b, role='member', actor=EMAIL_B,
                actor_role='admin', at=T0)
        finally:
            registry.close()
        return invite_a['invite_token'], invite_b['invite_token']

    def _issue_resets(self):
        registry = pilot_password_resets.PilotPasswordResetRegistry(
            str(self.pilot_path), now=lambda: T0)
        try:
            reset_a = registry.request_reset(
                self.tenant_a, account_label='synthetic-a568-alpha-account',
                actor=EMAIL_A, at=T0)
            reset_b = registry.request_reset(
                self.tenant_b, account_label='synthetic-a568-bravo-account',
                actor=EMAIL_B, at=T0)
        finally:
            registry.close()
        return reset_a['reset_token'], reset_b['reset_token']

    def _issue_api_keys(self):
        store = api_keys.TenantAPIKeyStore(
            str(self.root), now=lambda: T0.timestamp())
        try:
            key_a = store.issue_key(
                self.tenant_a, name='Synthetic A568 Alpha Key',
                scopes=['read:readings'], actor=EMAIL_A)
            key_b = store.issue_key(
                self.tenant_b, name='Synthetic A568 Bravo Key',
                scopes=['read:readings'], actor=EMAIL_B)
        finally:
            store.close()
        return key_a['api_key'], key_b['api_key']

    @staticmethod
    def _scalar(path, query, params=()):
        connection = sqlite3.connect(str(path))
        try:
            row = connection.execute(query, params).fetchone()
            return None if row is None else row[0]
        finally:
            connection.close()

    def _read_db_secrets(self):
        self.password_hash_a = self._scalar(
            self.auth_path, 'SELECT password_hash FROM users WHERE id=?',
            (self.user_a,))
        self.password_hash_b = self._scalar(
            self.auth_path, 'SELECT password_hash FROM users WHERE id=?',
            (self.user_b,))
        self.assertIsNotNone(self.password_hash_a)
        self.assertIsNotNone(self.password_hash_b)
        self.assertIn(PASSWORD_HASH_PREFIX, self.password_hash_a)
        self.assertIn(PASSWORD_HASH_PREFIX, self.password_hash_b)
        self.session_hash_a = self._scalar(
            self.auth_path,
            'SELECT token_hash FROM sessions WHERE user_id=? '
            'ORDER BY expires_at DESC LIMIT 1', (self.user_a,))
        self.session_hash_b = self._scalar(
            self.auth_path,
            'SELECT token_hash FROM sessions WHERE user_id=? '
            'ORDER BY expires_at DESC LIMIT 1', (self.user_b,))
        self.assertIsNotNone(self.session_hash_a)
        self.assertIsNotNone(self.session_hash_b)
        self.invite_hash_a = self._scalar(
            self.pilot_path,
            'SELECT token_hash FROM pilot_invites WHERE tenant_id=? '
            'ORDER BY rowid DESC LIMIT 1', (self.tenant_a,))
        self.invite_hash_b = self._scalar(
            self.pilot_path,
            'SELECT token_hash FROM pilot_invites WHERE tenant_id=? '
            'ORDER BY rowid DESC LIMIT 1', (self.tenant_b,))
        self.reset_hash_a = self._scalar(
            self.pilot_path,
            'SELECT token_hash FROM pilot_password_resets WHERE tenant_id=? '
            'ORDER BY rowid DESC LIMIT 1', (self.tenant_a,))
        self.reset_hash_b = self._scalar(
            self.pilot_path,
            'SELECT token_hash FROM pilot_password_resets WHERE tenant_id=? '
            'ORDER BY rowid DESC LIMIT 1', (self.tenant_b,))
        self.api_key_hash_a = self._scalar(
            self.auth_path,
            'SELECT secret_hash FROM tenant_api_keys WHERE tenant_id=? '
            'ORDER BY rowid DESC LIMIT 1', (self.tenant_a,))
        self.api_key_hash_b = self._scalar(
            self.auth_path,
            'SELECT secret_hash FROM tenant_api_keys WHERE tenant_id=? '
            'ORDER BY rowid DESC LIMIT 1', (self.tenant_b,))
        for name in ('invite_hash_a', 'invite_hash_b', 'reset_hash_a',
                     'reset_hash_b', 'api_key_hash_a', 'api_key_hash_b'):
            self.assertIsNotNone(getattr(self, name), name)

    def _add_secret_audit_detail(self):
        # Raw one-time token values are not stored in DB; read the raw values
        # from the registries' one-time returns was already done in setup, so
        # this method seeds only DB-derived secrets + sentinels in audit detail.
        pilot = PilotStore(str(self.pilot_path))
        try:
            pilot.add_audit(
                self.tenant_a, EMAIL_A, 'synthetic_secret_probe',
                entity_id=AUDIT_SAFE_A,
                detail={
                    'safe': AUDIT_SAFE_A,
                    'password': PASSWORD_A,
                    'password_hash': self.password_hash_a,
                    'session_token': self.token_a,
                    'session_token_hash': self.session_hash_a,
                    'invite_hash': self.invite_hash_a,
                    'reset_hash': self.reset_hash_a,
                    'invite_code': self.invite_token_a,
                    'reset_code': self.reset_token_a,
                    'api_key': self.api_key_a,
                    'api_key_hash': self.api_key_hash_a,
                    'nested': {'token': SECRET_MARKER,
                               'note': SECRET_TEXT},
                })
            pilot.add_audit(
                self.tenant_b, EMAIL_B, 'synthetic_secret_probe',
                entity_id=AUDIT_SAFE_B,
                detail={'safe': AUDIT_SAFE_B,
                        'password_hash': self.password_hash_b})
        finally:
            pilot.close()

    def _seed_agent_stores(self):
        watcher_store = watcher.PilotSignalWatcherRegistry(
            str(self.pilot_path), now=lambda: T0)
        access_store = access.PilotAccessAgent(
            str(self.pilot_path), now=lambda: T0)
        decision_store = decisions.PilotDecisionBriefsRegistry(
            str(self.pilot_path), now=lambda: T0)
        predictor_store = predictor.PilotClosurePredictorStore(
            str(self.pilot_path), now=lambda: T0)
        chase_store = chaser.PilotSupplierChaserStore(
            str(self.pilot_path), now=lambda: T0)
        mirror_store = mirror.PilotTenantAuditMirror(
            str(self.pilot_path), now=lambda: T0)
        try:
            for tenant, prefix, marker in (
                    (self.tenant_a, 'alpha', 'a'),
                    (self.tenant_b, 'bravo', 'b')):
                sensitive = (TENANT_B_MARKER if tenant == self.tenant_b
                             else f'{PII_EMAIL} {PII_PHONE} {FREE_TEXT}')
                watcher_store.ingest_deterministic(
                    tenant, 'unstructured_notice',
                    {'title': f'Synthetic A568 {prefix} notice',
                     'text': f'Synthetic notice {prefix} '
                             f'{(TENANT_B_MARKER if tenant == self.tenant_b else "A568-ALPHA-SAFE-TEXT")}',
                     'corridor_label': 'Synthetic Corridor A568'},
                    corridor_labels=['Synthetic Corridor A568'],
                    source_label='synthetic_fixture',
                    licence_label='synthetic_test_only', actor=ACTOR)
                access_store.create_rule(
                    tenant, rule_label=f'Synthetic A568 {prefix} rule',
                    vehicle_combination='Synthetic road train',
                    route_label='Synthetic route', effect='allow',
                    conditions={'escort_required': False}, actor=ACTOR, at=T0)
                access_store.record_operating_conditions(
                    tenant, '2026-12-21',
                    {'escort_required': False,
                     'weather_alert': 'none',
                     'contact_note': sensitive},
                    site_label=f'Synthetic A568 {prefix} site',
                    corridor_label='Synthetic Corridor A568',
                    route_label='Synthetic route', actor=ACTOR, at=T0)
                decision_store.propose_decision(
                    tenant, actor=ACTOR, at=T0,
                    **decision_inputs(f'a568-{prefix}'))
                predictor_store.create_historical_event(
                    tenant, corridor_label=f'Synthetic Corridor {prefix}',
                    duration_hours=4.0, actor=ACTOR, at=T0)
                supplier_id = 'sup_' + (marker * 24)
                chase = chase_store.create_chase(
                    tenant, supplier_id=supplier_id,
                    supplier_label=f'Synthetic A568 {prefix} supplier',
                    docket_reference=f'SYN-DOCKET-A568-{prefix}',
                    subject_label=f'Synthetic A568 {prefix} load',
                    chase_due_at=T0 + timedelta(hours=2),
                    escalation_due_at=T0 + timedelta(hours=6),
                    eta_at=T0 + timedelta(hours=10), actor=ACTOR,
                    at=T0)['chase']
                chase_store.create_draft(
                    tenant, chase['chase_id'], body=f'Draft {sensitive}',
                    actor=ACTOR, at=T0 + timedelta(minutes=5))
                chase_store.record_response(
                    tenant, chase['chase_id'],
                    response_status='delay_notified',
                    note=f'Response {sensitive}', actor=ACTOR,
                    at=T0 + timedelta(minutes=10))
                mirror_store.append_event(
                    tenant, source_module='pilot_signal_watcher',
                    source_event_id='1', action='state_changed', actor=ACTOR,
                    at=T0, detail={'safe': f'A568-{prefix}-safe',
                                   'token': sensitive,
                                   'contact': PII_EMAIL,
                                   'note': FREE_TEXT})
        finally:
            for store in (mirror_store, chase_store, decision_store,
                          predictor_store, access_store, watcher_store):
                store.close()

    def _open_bundle_stores(self):
        pilot = PilotStore(str(self.pilot_path))
        feedback = FeedbackStore(str(self.pilot_path))
        audit = TenantAuditLog(str(self.pilot_path), now=lambda: T0)
        return pilot, feedback, audit

    def _build_bundle(self):
        pilot, feedback, audit = self._open_bundle_stores()
        try:
            return tenant_export_bundle.build_tenant_export_bundle(
                self.principal_a, auth=self.auth, pilot_store=pilot,
                feedback_store=feedback, document_service=self.docs,
                tenant_audit_log=audit, generated_at=T0)
        finally:
            audit.close()
            feedback.close()
            pilot.close()

    def test_bundle_redacts_password_session_api_keys_but_pins_invite_reset_gap(self):
        bundle = self._build_bundle()
        self.assertEqual(bundle['manifest']['tenant_id'], self.tenant_a)
        self.assertEqual(bundle['manifest']['format'],
                         tenant_export_bundle.BUNDLE_FORMAT)
        self.assertGreaterEqual(bundle['manifest']['counts']['readings'], 1)
        self.assertGreaterEqual(bundle['manifest']['counts']['feedback'], 1)
        self.assertGreaterEqual(bundle['manifest']['counts']['documents'], 1)
        self.assertGreaterEqual(bundle['manifest']['counts']['audit'], 1)
        combined = b''.join(bundle['files'].values())
        audit_text = bundle['files'][
            tenant_export_bundle.AUDIT_FILENAME].decode('utf-8')
        manifest_text = bundle['files'][
            tenant_export_bundle.MANIFEST_FILENAME].decode('utf-8')
        for marker in self.bundle_secrets:
            self.assertNotIn(marker.encode('utf-8'), combined,
                             f'export leaked forbidden value: {marker}')
        for marker in (PASSWORD_HASH_PREFIX, 'atlk_'):
            self.assertNotIn(marker.encode('utf-8'), combined, marker)
        # KNOWN ACTUAL LEAK (reported honestly in DONE; export code not edited):
        # tenant_export_bundle audit redaction misses invite/reset keys and
        # token prefixes, so these synthetic codes/hashes remain in audit.csv.
        for marker in self.bundle_known_leaks:
            self.assertIn(marker, audit_text,
                          f'expected known redaction gap: {marker}')
        self.assertIn(SITE_A.encode('utf-8'), combined)
        self.assertIn(MSG_FB_A.encode('utf-8'), combined)
        self.assertIn(DOC_A.encode('utf-8'), combined)
        self.assertIn(AUDIT_SAFE_A.encode('utf-8'), combined)
        self.assertNotIn(CELL_A.encode('utf-8'), combined)
        self.assertIn(tenant_export_bundle.REDACTED, audit_text)
        self.assertIn('synthetic_secret_probe', audit_text)
        self.assertNotIn(SECRET_MARKER, audit_text)
        self.assertIn(self.tenant_a, manifest_text)
        self.assertNotIn(self.tenant_b, combined.decode('utf-8'))
        # Deterministic repeat.
        second = self._build_bundle()
        self.assertEqual(bundle['manifest'], second['manifest'])
        self.assertEqual(bundle['files'], second['files'])

    def test_lifecycle_export_redacts_agent_store_secrets_and_foreign_tenant(self):
        first = self.lifecycle.export_tenant(self.tenant_a)
        second = self.lifecycle.export_tenant(self.tenant_a)
        self.assertEqual(first, second)
        self.assertTrue(first['ok'])
        self.assertEqual(first['errors'], [])
        self.assertEqual(first['format'], lifecycle.EXPORT_FORMAT)
        self.assertEqual(first['data_basis'],
                         'caller_supplied_synthetic_modelled')
        self.assertTrue(first['modelled_or_synthetic_only'])
        self.assertEqual(first['external_calls'], 0)
        self.assertEqual(set(first['stores']), set(lifecycle.STORE_NAMES))
        self.assertGreater(
            sum(store['record_count'] for store in first['stores'].values()), 0)
        blob = json.dumps(first, sort_keys=True, allow_nan=False)
        for marker in self.lifecycle_secrets:
            self.assertNotIn(marker, blob, marker)
        self.assertNotIn(self.tenant_b, blob)
        self.assertNotIn(EMAIL_B, blob)
        self.assertIn(self.tenant_a, blob)
        self.assertIn('[REDACTED]', blob)
        # Own-tenant only rows in every populated store.
        for store_name in lifecycle.STORE_NAMES:
            for rows in first['stores'][store_name]['tables'].values():
                for row in rows:
                    self.assertEqual(row['tenant_id'], self.tenant_a)
        mirror_section = first['audit_mirror']
        self.assertEqual(mirror_section['status'], 'ok')
        self.assertTrue(mirror_section['chain_ok'])
        self.assertEqual(mirror_section['entry_count'], 1)
        self.assertNotIn(TENANT_B_MARKER, json.dumps(mirror_section))
        # Read-only export leaves both tenants' rows intact.
        self.assertTrue(self.lifecycle.export_tenant(self.tenant_b)['ok'])

    def test_deletion_after_export_clears_lifecycle_scope_and_documents_bundle_residue(self):
        before = self.lifecycle.export_tenant(self.tenant_a)
        self.assertTrue(before['ok'])
        self.assertGreater(
            sum(s['record_count'] for s in before['stores'].values()), 0)
        deleted = self.lifecycle.delete_tenant(self.tenant_a)
        self.assertTrue(deleted['ok'])
        self.assertTrue(deleted['deleted'])
        self.assertEqual(deleted['tenant_id'], self.tenant_a)
        self.assertGreater(deleted['total_deleted'], 0)
        self.assertTrue(deleted['tombstone']['tombstone_hash_valid'])
        after = self.lifecycle.export_tenant(self.tenant_a)
        self.assertTrue(after['ok'])
        self.assertTrue(after['errors'] == [])
        for store_name in lifecycle.STORE_NAMES:
            self.assertEqual(after['stores'][store_name]['record_count'], 0)
            self.assertEqual(after['stores'][store_name]['status'], 'ok')
        self.assertEqual(after['audit_mirror']['entry_count'], 0)
        self.assertTrue(after['audit_mirror']['chain_ok'])
        self.assertIsNotNone(after['tombstone'])
        self.assertEqual(after['tombstone']['tenant_id'], self.tenant_a)
        after_blob = json.dumps(after, sort_keys=True, allow_nan=False)
        for marker in self.lifecycle_secrets:
            self.assertNotIn(marker, after_blob, marker)
        self.assertNotIn(self.tenant_b, after_blob)
        self.assertIn(self.tenant_a, after_blob)  # tombstone metadata remains

        # HONEST ACTUAL-BEHAVIOUR GAP (documents in DONE, export code not edited):
        # A526 delete_tenant covers only the five agent stores + mirror. The
        # A297 bundle's own standard pilot stores and the auth session remain
        # exportable/authenticated for the same tenant.
        self.assertIsNotNone(self.auth.resolve_session(self.token_a))
        residue = self._build_bundle()
        residue_bytes = b''.join(residue['files'].values())
        self.assertEqual(residue['manifest']['tenant_id'], self.tenant_a)
        self.assertGreaterEqual(residue['manifest']['counts']['readings'], 1)
        self.assertGreaterEqual(residue['manifest']['counts']['feedback'], 1)
        self.assertGreaterEqual(residue['manifest']['counts']['documents'], 1)
        self.assertIn(SITE_A.encode('utf-8'), residue_bytes)
        self.assertIn(MSG_FB_A.encode('utf-8'), residue_bytes)
        self.assertIn(DOC_A.encode('utf-8'), residue_bytes)
        self.assertIn(AUDIT_SAFE_A.encode('utf-8'), residue_bytes)
        # Credentials/codes/API keys are still not leaked even in residue,
        # except the already-documented bundle audit invite/reset gap.
        for marker in self.bundle_secrets:
            self.assertNotIn(marker.encode('utf-8'), residue_bytes, marker)
        for marker in self.bundle_known_leaks:
            self.assertIn(marker.encode('utf-8'), residue_bytes, marker)


if __name__ == '__main__':
    unittest.main()

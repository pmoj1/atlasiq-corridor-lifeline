"""A468 merged-tree pilot-gate backup/restore proof (synthetic/local only).

Path note: the assigned path ``tests/test_pilot_backup_restore_proof.py``
already exists on origin from A195 (commit c590863) and was preserved
untouched. This NEW focused proof file adds merged-tree coverage across newer
tenant stores in the existing private ``auth.sqlite3`` / ``pilot.sqlite3``
data set without editing any production module, existing test or sibling lane.

Composes existing backup/restore/drill primitives by import only:
- ``pilot_backup.backup_pilot_data`` / ``restore_pilot_data`` (verified
  manifest, new-path-only restore, hashes/integrity before target creation);
- ``pilot_backup_drill.run_backup_restore_drill`` and its read-only table
  fingerprint helpers (counts/row checksums, tree hashes, recovery checks);
- existing tenant stores (readings/feedback/audit/deletion/export/consent/
  legal-hold/feature-flag/notification-pref/feedback-survey/release/escalation
  contact) sharing the private pilot SQLite set with two synthetic tenants.

No real data, names, emails, passwords, customers, secrets, network/provider
calls, deployment or package installs are used. Synthetic local temp dirs on
the test TMPDIR only. **NOT YET READY FOR PILOTS** retained.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from corridor_lifeline import pilot_backup
from corridor_lifeline import pilot_backup_drill as drill
from corridor_lifeline import pilot_escalation_contacts as escalation_contacts
from corridor_lifeline import pilot_feedback_surveys as surveys
from corridor_lifeline import pilot_release_registry as releases
from corridor_lifeline.feedback_loop import FeedbackStore
from corridor_lifeline.pilot_consent_registry import PilotConsentRegistry
from corridor_lifeline.pilot_deletion_requests import PilotDeletionRequestStore
from corridor_lifeline.pilot_export_requests import PilotExportRequestRegistry
from corridor_lifeline.pilot_feature_flags import FeatureFlagStore
from corridor_lifeline.pilot_legal_holds import PilotLegalHoldStore
from corridor_lifeline.pilot_notification_prefs import (
    PilotNotificationPreferenceStore,
)
from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.sqlite_backup import BackupError, verify_database
from corridor_lifeline.tenant_audit import TenantAuditLog
from corridor_lifeline.tenant_auth import TenantAuthStore

ROOT = Path(__file__).resolve().parents[1]
BASE = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
BASE_TS = BASE.timestamp()
TENANT_A = 'ten_a468_alpha'
TENANT_B = 'ten_a468_bravo'
EMAIL_A = 'synthetic.a468.alpha@example.invalid'
EMAIL_B = 'synthetic.a468.bravo@example.invalid'
PASSWORD_A = 'synthetic-a468-alpha-password-1'
PASSWORD_B = 'synthetic-a468-bravo-password-2'
ACTOR_A = 'synthetic-actor-a468-alpha'
ACTOR_B = 'synthetic-actor-a468-bravo'
SITE_A = 'synthetic-a468-alpha-site'
SITE_B = 'synthetic-a468-bravo-site'
SHARED_SITE = 'synthetic-a468-shared-site'
LABEL_A = 'synthetic-a468-alpha-label'
LABEL_B = 'synthetic-a468-bravo-label'
SYNTHETIC_MARKERS = (
    TENANT_A, TENANT_B, EMAIL_A, EMAIL_B, PASSWORD_A, PASSWORD_B,
    ACTOR_A, ACTOR_B, SITE_A, SITE_B, LABEL_A, LABEL_B,
    'synthetic-a468-alpha-message', 'synthetic-a468-bravo-message',
)


def _iso_at(seconds=0):
    return (BASE + timedelta(seconds=seconds)).isoformat(timespec='microseconds')


def _seed_tenants(live_dir):
    """Seed two synthetic tenants across existing shared pilot SQLite stores."""
    auth_path = str(live_dir / 'auth.sqlite3')
    pilot_path = str(live_dir / 'pilot.sqlite3')

    # Deterministic safe synthetic ids (auth normally generates random hex);
    # patch only the auth ID calls so fixtures stay repeatable.
    id_counter = [0]

    def fixed_auth_hex(n):
        id_counter[0] += 1
        prefix = 'a468aa%02d' % id_counter[0]
        return (prefix + 'b' * (2 * n - len(prefix)))[:2 * n]

    auth = TenantAuthStore(auth_path, iterations=1000,
                           now=lambda: BASE_TS)
    try:
        with patch('corridor_lifeline.tenant_auth.secrets.token_hex',
                   side_effect=fixed_auth_hex):
            tenant_a = auth.create_tenant('Synthetic A468 Alpha Operator')
            tenant_b = auth.create_tenant('Synthetic A468 Bravo Operator')
            user_a = auth.create_user(tenant_a, EMAIL_A, PASSWORD_A, 'admin')
            user_b = auth.create_user(tenant_b, EMAIL_B, PASSWORD_B, 'member')
        token_a, _ = auth.authenticate(EMAIL_A, PASSWORD_A)
        token_b, _ = auth.authenticate(EMAIL_B, PASSWORD_B)
        assert auth.resolve_session(token_a)['tenant_id'] == tenant_a
        assert auth.resolve_session(token_b)['tenant_id'] == tenant_b
        assert auth.verify_audit_chain()['ok']
    finally:
        auth.close()

    pilot = PilotStore(pilot_path)
    try:
        def reading(site_id, measured_at, fuel_level_l):
            return {
                'site_id': site_id, 'measured_at': measured_at,
                'tank_capacity_l': 500000, 'fuel_level_l': fuel_level_l,
                'burn_lph': 4200, 'reserve_l': 50000,
                'next_delivery_at': '2026-12-23T12:00:00+00:00',
                'next_delivery_l': 100000, 'delivery_confirmed': False,
            }
        pilot.insert_readings(tenant_a, [
            reading(SHARED_SITE, _iso_at(0), 185000),
            reading(SITE_A, _iso_at(60), 184000),
        ], actor=EMAIL_A, source='manual')
        pilot.insert_readings(tenant_b, [
            reading(SHARED_SITE, _iso_at(0), 220000),
            reading(SITE_B, _iso_at(120), 171000),
        ], actor=EMAIL_B, source='csv_import')
        pilot.add_audit(tenant_a, ACTOR_A, 'data_export', entity_id=SITE_A,
                        detail={'format': 'csv', 'row_count': 2})
        pilot.add_audit(tenant_b, ACTOR_B, 'data_export', entity_id=SITE_B,
                        detail={'format': 'csv', 'row_count': 2})
        assert pilot.verify_audit_chain()['ok']
    finally:
        pilot.close()

    feedback = FeedbackStore(pilot_path)
    try:
        feedback.create_feedback(
            tenant_a, {'category': 'bug', 'title': LABEL_A,
                       'message': 'synthetic-a468-alpha-message'},
            actor=ACTOR_A)
        feedback.create_feedback(
            tenant_b, {'category': 'feature', 'title': LABEL_B,
                       'message': 'synthetic-a468-bravo-message'},
            actor=ACTOR_B)
    finally:
        feedback.close()

    audit = TenantAuditLog(pilot_path, now=lambda: BASE_TS)
    try:
        audit.append(tenant_a, ACTOR_A, 'login_succeeded', entity_id=SITE_A,
                     detail={'note': LABEL_A})
        audit.append(tenant_b, ACTOR_B, 'login_succeeded', entity_id=SITE_B,
                     detail={'note': LABEL_B})
        assert audit.verify_chain()['ok']
    finally:
        audit.close()

    deletion = PilotDeletionRequestStore(pilot_path, now=lambda: BASE_TS)
    try:
        deletion.submit_request(
            tenant_a, categories=['readings'], reason=LABEL_A,
            actor=ACTOR_A, request_id='req-a468-alpha', now=BASE)
        deletion.submit_request(
            tenant_b, categories=['feedback'], reason=LABEL_B,
            actor=ACTOR_B, request_id='req-a468-bravo', now=BASE)
    finally:
        deletion.close()

    exports = PilotExportRequestRegistry(pilot_path, now=lambda: BASE_TS)
    try:
        exports.request_export(tenant_a, requested_by=ACTOR_A,
                               datasets=['readings'], duration_seconds=3600)
        exports.request_export(tenant_b, requested_by=ACTOR_B,
                               datasets=['audit'], duration_seconds=3600)
    finally:
        exports.close()

    consent = PilotConsentRegistry(pilot_path, now=lambda: BASE_TS)
    try:
        consent.register_document(
            tenant_a, 'privacy_notice_a468', 'v1', actor_role='admin',
            actor_id=ACTOR_A, at=BASE)
        consent.acknowledge(
            tenant_a, 'privacy_notice_a468', 'v1', 'admin', ACTOR_A,
            acknowledgement_id='ack_a468_alpha', at=BASE)
        consent.register_document(
            tenant_b, 'privacy_notice_a468', 'v1', actor_role='member',
            actor_id=ACTOR_B, at=BASE)
        consent.acknowledge(
            tenant_b, 'privacy_notice_a468', 'v1', 'member', ACTOR_B,
            acknowledgement_id='ack_a468_bravo', at=BASE)
    finally:
        consent.close()

    holds = PilotLegalHoldStore(pilot_path, now=lambda: BASE_TS)
    try:
        holds.place_hold(
            tenant_a, scope='site', reason_code='litigation',
            role='legal_admin', resource_id=SITE_A, actor=ACTOR_A,
            hold_id='hold-a468-alpha', at=BASE)
        holds.place_hold(
            tenant_b, scope='readings', reason_code='dispute',
            role='tenant_admin', resource_id=SITE_B, actor=ACTOR_B,
            hold_id='hold-a468-bravo', at=BASE)
    finally:
        holds.close()

    flags = FeatureFlagStore(pilot_path, now=lambda: BASE_TS)
    try:
        flags.set_flag(tenant_a, 'pilot.feedback_loop', False, actor=ACTOR_A)
        flags.set_flag(tenant_b, 'pilot.feedback_loop', False, actor=ACTOR_B)
    finally:
        flags.close()

    prefs = PilotNotificationPreferenceStore(pilot_path, now=lambda: BASE_TS)
    try:
        prefs.set_preferences(
            tenant_a, 'user-a468-alpha', email_enabled=True,
            webhook_enabled=False, in_app_enabled=True, actor=ACTOR_A)
        prefs.set_preferences(
            tenant_b, 'user-a468-bravo', email_enabled=False,
            webhook_enabled=True, in_app_enabled=True, actor=ACTOR_B)
    finally:
        prefs.close()

    survey_registry = surveys.PilotFeedbackSurveyRegistry(
        pilot_path, now=lambda: BASE_TS)
    try:
        s_a = survey_registry.create_survey(
            tenant_a, survey_label=LABEL_A, actor=ACTOR_A, at=BASE,
            survey_id='srv_' + 'a' * 24)
        s_b = survey_registry.create_survey(
            tenant_b, survey_label=LABEL_B, actor=ACTOR_B, at=BASE,
            survey_id='srv_' + 'b' * 24)
        survey_registry.open_survey(
            tenant_a, s_a['survey_id'], actor=ACTOR_A,
            at=BASE + timedelta(seconds=1))
        survey_registry.open_survey(
            tenant_b, s_b['survey_id'], actor=ACTOR_B,
            at=BASE + timedelta(seconds=1))
        survey_registry.record_response(
            tenant_a, s_a['survey_id'], score=5, actor=ACTOR_A,
            at=BASE + timedelta(seconds=2))
        survey_registry.record_response(
            tenant_b, s_b['survey_id'], score=2, actor=ACTOR_B,
            at=BASE + timedelta(seconds=2))
    finally:
        survey_registry.close()

    release_registry = releases.PilotReleaseRegistry(
        pilot_path, now=lambda: BASE_TS)
    try:
        release_registry.create_release(
            tenant_a, version_label=LABEL_A, channel='pilot',
            notes_label='synthetic release note alpha', actor=ACTOR_A,
            at=BASE, release_id='rel_' + 'a' * 24)
        release_registry.create_release(
            tenant_b, version_label=LABEL_B, channel='internal',
            notes_label='synthetic release note bravo', actor=ACTOR_B,
            at=BASE, release_id='rel_' + 'b' * 24)
    finally:
        release_registry.close()

    contact_registry = escalation_contacts.PilotEscalationContactRegistry(
        pilot_path, now=lambda: BASE_TS)
    try:
        contact_registry.create_contact(
            tenant_a, role_label=LABEL_A, tier=1,
            channel_label='synthetic-radio',
            acknowledgement_timeout_minutes=15, actor=ACTOR_A, at=BASE,
            contact_id='esc_' + 'a' * 24)
        contact_registry.create_contact(
            tenant_b, role_label=LABEL_B, tier=3,
            channel_label='synthetic-sms',
            acknowledgement_timeout_minutes=45, actor=ACTOR_B, at=BASE,
            contact_id='esc_' + 'b' * 24)
    finally:
        contact_registry.close()

    return {
        'tenant_a': tenant_a, 'tenant_b': tenant_b,
        'user_a': user_a, 'user_b': user_b,
    }


def _sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


class PilotBackupRestoreProofA468Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.live_dir = self.root / 'live-data'
        self.live_dir.mkdir(mode=0o700)

    def test_merged_pilot_stores_backup_wipe_restore_counts_checksums_and_isolation(self):
        ids = _seed_tenants(self.live_dir)
        before_fingerprint = drill._database_fingerprint(self.live_dir)
        self.assertIn('auth.sqlite3', before_fingerprint)
        self.assertIn('pilot.sqlite3', before_fingerprint)
        # Many merged-tree tenant stores must have written rows in the
        # shared pilot.sqlite3 backup set (not only base readings/audit).
        pilot_tables = before_fingerprint['pilot.sqlite3']['tables']
        for table in (
                'pilot_readings', 'pilot_audit', 'pilot_feedback',
                'tenant_audit_log', 'pilot_deletion_requests',
                'pilot_export_requests', 'pilot_consent_documents',
                'pilot_consent_acknowledgements', 'pilot_legal_holds',
                'pilot_feature_flags', 'pilot_notification_preferences',
                'pilot_feedback_surveys', 'pilot_feedback_survey_responses',
                'pilot_release_registry',
                'pilot_escalation_contacts'):
            self.assertIn(table, pilot_tables)
            self.assertGreater(pilot_tables[table]['rows'], 0, table)
        self.assertEqual(
            before_fingerprint['pilot.sqlite3']['integrity'], 'ok')
        self.assertEqual(before_fingerprint['auth.sqlite3']['integrity'], 'ok')

        backup_dir = self.root / 'snapshot'
        backup_receipt = pilot_backup.backup_pilot_data(
            self.live_dir, backup_dir, timeout_seconds=30.0)
        manifest_path = backup_dir / 'manifest.json'
        manifest_text = manifest_path.read_text(encoding='utf-8')
        manifest = json.loads(manifest_text)
        self.assertFalse(backup_receipt['encrypted'])
        self.assertFalse(manifest['encrypted'])
        self.assertEqual(set(backup_receipt['files']),
                         {'auth.sqlite3', 'pilot.sqlite3'})
        self.assertEqual(set(manifest['files']),
                         {'auth.sqlite3', 'pilot.sqlite3'})
        for name, entry in backup_receipt['files'].items():
            self.assertEqual(entry['sha256'], _sha256_file(backup_dir / name))
            self.assertEqual(manifest['files'][name]['sha256'],
                             entry['sha256'])
            self.assertEqual(entry['integrity'], 'ok')
            self.assertEqual(verify_database(backup_dir / name)['integrity'],
                             'ok')
        for marker in SYNTHETIC_MARKERS:
            self.assertNotIn(marker, manifest_text)
        backup_tree_before = drill._tree_hashes(backup_dir)

        # Wipe the live source completely before restoring.
        shutil.rmtree(self.live_dir)
        self.assertFalse(self.live_dir.exists())
        restored_dir = self.root / 'restored-data'
        restored_receipt = pilot_backup.restore_pilot_data(
            backup_dir, restored_dir, timeout_seconds=30.0)
        self.assertEqual(restored_receipt['files'], backup_receipt['files'])
        self.assertFalse(restored_receipt['encrypted'])
        self.assertEqual(oct(restored_dir.stat().st_mode & 0o777), '0o700')
        for name in ('auth.sqlite3', 'pilot.sqlite3'):
            self.assertEqual(
                oct((restored_dir / name).stat().st_mode & 0o777), '0o600')
            self.assertEqual(_sha256_file(restored_dir / name),
                             backup_receipt['files'][name]['sha256'])
        self.assertEqual(drill._tree_hashes(backup_dir), backup_tree_before)
        self.assertFalse(self.live_dir.exists())

        # Counts + canonical row checksums match pre-backup for every table.
        restored_fingerprint = drill._database_fingerprint(restored_dir)
        counts_match, checksums_match, integrity_ok = drill._compare_fingerprints(
            before_fingerprint, restored_fingerprint)
        self.assertTrue(counts_match)
        self.assertTrue(checksums_match)
        self.assertTrue(integrity_ok)
        restored_tree = drill._tree_hashes(restored_dir)
        for name, entry in backup_receipt['files'].items():
            self.assertEqual(restored_tree[name], entry['sha256'])
        for name in ('auth.sqlite3', 'pilot.sqlite3'):
            self.assertEqual(backup_tree_before[name],
                             restored_tree[name])

        # Reopen restored stores: own-tenant data/sentinels/counts survive
        # and cross-tenant isolation remains intact in the restored copy.
        auth = TenantAuthStore(str(restored_dir / 'auth.sqlite3'),
                               iterations=1000, now=lambda: BASE_TS)
        try:
            self.assertTrue(auth.verify_audit_chain()['ok'])
            token_a, principal_a = auth.authenticate(EMAIL_A, PASSWORD_A)
            token_b, principal_b = auth.authenticate(EMAIL_B, PASSWORD_B)
            self.assertEqual(principal_a['tenant_id'], ids['tenant_a'])
            self.assertEqual(principal_b['tenant_id'], ids['tenant_b'])
            self.assertEqual(auth.resolve_session(token_a)['tenant_id'],
                             ids['tenant_a'])
            self.assertEqual(auth.resolve_session(token_b)['tenant_id'],
                             ids['tenant_b'])
            self.assertEqual(auth.require_tenant(
                principal_a, ids['tenant_a']), principal_a)
            with self.assertRaises(Exception):
                auth.require_tenant(principal_a, ids['tenant_b'])
        finally:
            auth.close()

        pilot = PilotStore(restored_dir / 'pilot.sqlite3')
        try:
            self.assertTrue(pilot.verify_audit_chain()['ok'])
            readings_a = pilot.list_readings(ids['tenant_a'])
            readings_b = pilot.list_readings(ids['tenant_b'])
            self.assertEqual(len(readings_a), 2)
            self.assertEqual(len(readings_b), 2)
            self.assertEqual({item['site_id'] for item in readings_a},
                             {SHARED_SITE, SITE_A})
            self.assertEqual({item['site_id'] for item in readings_b},
                             {SHARED_SITE, SITE_B})
            self.assertTrue(all(item['tenant_id'] == ids['tenant_a']
                                for item in readings_a))
            self.assertTrue(all(item['tenant_id'] == ids['tenant_b']
                                for item in readings_b))
            self.assertTrue(pilot.list_readings(ids['tenant_a']))
            self.assertEqual(pilot.list_readings('ten_missing_a468'), [])
        finally:
            pilot.close()

        # Newer stores restored with per-tenant counts and isolation.
        audit = TenantAuditLog(str(restored_dir / 'pilot.sqlite3'),
                               now=lambda: BASE_TS)
        try:
            self.assertEqual(len(audit.query(ids['tenant_a'])), 1)
            self.assertEqual(len(audit.query(ids['tenant_b'])), 1)
            self.assertEqual(audit.query(ids['tenant_a'])[0]['tenant_id'],
                             ids['tenant_a'])
            self.assertEqual(audit.query(ids['tenant_b'])[0]['tenant_id'],
                             ids['tenant_b'])
            self.assertTrue(audit.verify_chain()['ok'])
        finally:
            audit.close()

        deletion = PilotDeletionRequestStore(
            str(restored_dir / 'pilot.sqlite3'), now=lambda: BASE_TS)
        try:
            self.assertEqual(len(deletion.list_requests(ids['tenant_a'])), 1)
            self.assertEqual(len(deletion.list_requests(ids['tenant_b'])), 1)
            self.assertEqual(deletion.list_requests(ids['tenant_a'])[0]
                             ['tenant_id'], ids['tenant_a'])
            self.assertEqual(deletion.list_requests(ids['tenant_b'])[0]
                             ['tenant_id'], ids['tenant_b'])
            self.assertIsNone(deletion.get_request(
                ids['tenant_a'], 'req-a468-bravo'))
        finally:
            deletion.close()

        exports = PilotExportRequestRegistry(
            str(restored_dir / 'pilot.sqlite3'), now=lambda: BASE_TS)
        try:
            self.assertEqual(exports.list_requests(ids['tenant_a'])['count'], 1)
            self.assertEqual(exports.list_requests(ids['tenant_b'])['count'], 1)
            self.assertEqual(exports.list_requests(ids['tenant_a'])['items'][0]
                             ['tenant_id'], ids['tenant_a'])
            self.assertEqual(exports.list_requests(ids['tenant_b'])['items'][0]
                             ['tenant_id'], ids['tenant_b'])
        finally:
            exports.close()

        consent = PilotConsentRegistry(
            str(restored_dir / 'pilot.sqlite3'), now=lambda: BASE_TS)
        try:
            self.assertEqual(len(consent.list_documents(ids['tenant_a'])), 1)
            self.assertEqual(len(consent.list_documents(ids['tenant_b'])), 1)
            self.assertEqual(len(consent.list_acknowledgements(
                ids['tenant_a'])), 1)
            self.assertEqual(len(consent.list_acknowledgements(
                ids['tenant_b'])), 1)
            self.assertIsNone(consent.get_acknowledgement(
                ids['tenant_a'], 'ack_a468_bravo'))
        finally:
            consent.close()

        holds = PilotLegalHoldStore(
            str(restored_dir / 'pilot.sqlite3'), now=lambda: BASE_TS)
        try:
            self.assertEqual(len(holds.list_holds(ids['tenant_a'])), 1)
            self.assertEqual(len(holds.list_holds(ids['tenant_b'])), 1)
            self.assertEqual(holds.list_holds(ids['tenant_a'])[0]['tenant_id'],
                             ids['tenant_a'])
            self.assertEqual(holds.list_holds(ids['tenant_b'])[0]['tenant_id'],
                             ids['tenant_b'])
        finally:
            holds.close()

        flags = FeatureFlagStore(
            str(restored_dir / 'pilot.sqlite3'), now=lambda: BASE_TS)
        try:
            self.assertFalse(flags.is_enabled(
                ids['tenant_a'], 'pilot.feedback_loop'))
            self.assertFalse(flags.is_enabled(
                ids['tenant_b'], 'pilot.feedback_loop'))
            self.assertEqual(len(flags.list_overrides(ids['tenant_a'])), 1)
            self.assertEqual(len(flags.list_overrides(ids['tenant_b'])), 1)
        finally:
            flags.close()

        prefs = PilotNotificationPreferenceStore(
            str(restored_dir / 'pilot.sqlite3'), now=lambda: BASE_TS)
        try:
            rec_a = prefs.get_preferences(ids['tenant_a'], 'user-a468-alpha')
            rec_b = prefs.get_preferences(ids['tenant_b'], 'user-a468-bravo')
            self.assertEqual(rec_a['tenant_id'], ids['tenant_a'])
            self.assertEqual(rec_b['tenant_id'], ids['tenant_b'])
            self.assertIsNone(prefs.get_preferences(
                ids['tenant_a'], 'user-a468-bravo'))
        finally:
            prefs.close()

        survey_registry = surveys.PilotFeedbackSurveyRegistry(
            str(restored_dir / 'pilot.sqlite3'), now=lambda: BASE_TS)
        try:
            listed_a = survey_registry.list_surveys(ids['tenant_a'])
            listed_b = survey_registry.list_surveys(ids['tenant_b'])
            self.assertEqual(listed_a['count'], 1)
            self.assertEqual(listed_b['count'], 1)
            self.assertEqual(listed_a['items'][0]['survey_id'],
                             'srv_' + 'a' * 24)
            self.assertEqual(listed_b['items'][0]['survey_id'],
                             'srv_' + 'b' * 24)
            roll_a = survey_registry.survey_rollup(
                ids['tenant_a'], 'srv_' + 'a' * 24)
            roll_b = survey_registry.survey_rollup(
                ids['tenant_b'], 'srv_' + 'b' * 24)
            self.assertEqual((roll_a['response_count'], roll_a['mean_score']),
                             (1, 5.0))
            self.assertEqual((roll_b['response_count'], roll_b['mean_score']),
                             (1, 2.0))
            self.assertIsNone(survey_registry.get_survey(
                ids['tenant_a'], 'srv_' + 'b' * 24))
        finally:
            survey_registry.close()

        releases_registry = releases.PilotReleaseRegistry(
            str(restored_dir / 'pilot.sqlite3'), now=lambda: BASE_TS)
        try:
            self.assertEqual(releases_registry.list_releases(
                ids['tenant_a'])['count'], 1)
            self.assertEqual(releases_registry.list_releases(
                ids['tenant_b'])['count'], 1)
            self.assertEqual(releases_registry.get_release(
                ids['tenant_a'], 'rel_' + 'a' * 24)['version_label'], LABEL_A)
            self.assertEqual(releases_registry.get_release(
                ids['tenant_b'], 'rel_' + 'b' * 24)['version_label'], LABEL_B)
            self.assertIsNone(releases_registry.get_release(
                ids['tenant_a'], 'rel_' + 'b' * 24))
        finally:
            releases_registry.close()

        contacts_registry = escalation_contacts.PilotEscalationContactRegistry(
            str(restored_dir / 'pilot.sqlite3'), now=lambda: BASE_TS)
        try:
            chain_a = contacts_registry.escalation_chain(ids['tenant_a'])
            chain_b = contacts_registry.escalation_chain(ids['tenant_b'])
            self.assertEqual(chain_a['count'], 1)
            self.assertEqual(chain_b['count'], 1)
            self.assertEqual(chain_a['items'][0]['contact_id'],
                             'esc_' + 'a' * 24)
            self.assertEqual(chain_b['items'][0]['contact_id'],
                             'esc_' + 'b' * 24)
            self.assertEqual(chain_a['items'][0]['tier'], 1)
            self.assertEqual(chain_b['items'][0]['tier'], 3)
            self.assertIsNone(contacts_registry.get_contact(
                ids['tenant_a'], 'esc_' + 'b' * 24))
        finally:
            contacts_registry.close()

    def test_existing_drill_passes_and_corrupted_backup_rejected_secret_free(self):
        # Existing merged-tree synthetic drill must pass all its checks.
        report = drill.run_backup_restore_drill(timeout_seconds=30.0)
        self.assertEqual(report['status'], 'pass')
        self.assertTrue(report['synthetic_only'])
        self.assertFalse(report['encrypted'])
        self.assertTrue(all(report['checks'].values()), report['checks'])
        report_text = json.dumps(report, sort_keys=True)
        for marker in (
                drill.PASSWORD_A, drill.PASSWORD_B, drill.EMAIL_A,
                drill.EMAIL_B, *drill.SYNTHETIC_LEVELS):
            self.assertNotIn(marker, report_text)

        # Build a small synthetic backup set for corruption rejection.
        live_dir = self.root / 'corrupt-source'
        live_dir.mkdir(mode=0o700)
        ids = _seed_tenants(live_dir)
        backup_dir = self.root / 'good-snapshot'
        receipt = pilot_backup.backup_pilot_data(live_dir, backup_dir)
        auth_bytes = (live_dir / 'auth.sqlite3').read_bytes()
        self.assertTrue(any(marker.encode('utf-8') in auth_bytes
                            for marker in (EMAIL_A, EMAIL_B)))
        corrupt_dir = self.root / 'corrupt-snapshot'
        shutil.copytree(backup_dir, corrupt_dir)
        raw = (corrupt_dir / 'pilot.sqlite3').read_bytes()
        sentinel = b'SYNTHETIC-A468-CORRUPT-SENTINEL-NOT-A-DB'
        (corrupt_dir / 'pilot.sqlite3').write_bytes(raw + sentinel)
        target = self.root / 'must-not-exist'
        with self.assertRaises(BackupError) as caught:
            pilot_backup.restore_pilot_data(str(corrupt_dir), str(target))
        error_text = str(caught.exception)
        self.assertNotIn('SYNTHETIC-A468-CORRUPT-SENTINEL', error_text)
        self.assertNotIn(PASSWORD_A, error_text)
        self.assertNotIn(EMAIL_A, error_text)
        self.assertNotIn('Traceback', error_text)
        self.assertEqual(str(caught.exception),
                         'Backup snapshot hash mismatch: pilot.sqlite3')
        self.assertFalse(target.exists())

        # Corrupt SQLite bytes with matching manifest hash are still rejected
        # before any target output, with a fixed generic CLI error and no
        # secret/content/path/stack leakage.
        sqlite_corrupt = self.root / 'sqlite-corrupt-snapshot'
        shutil.copytree(backup_dir, sqlite_corrupt)
        bad_bytes = b'NOT-A-SQLITE-DB-' + sentinel
        (sqlite_corrupt / 'auth.sqlite3').write_bytes(bad_bytes)
        manifest_path = sqlite_corrupt / 'manifest.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        manifest['files']['auth.sqlite3']['sha256'] = hashlib.sha256(
            bad_bytes).hexdigest()
        manifest['files']['auth.sqlite3']['size_bytes'] = len(bad_bytes)
        manifest_path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + '\n',
            encoding='utf-8')
        target_cli = self.root / 'cli-must-not-exist'
        with self.assertRaises((BackupError, sqlite3.DatabaseError)) as caught:
            pilot_backup.restore_pilot_data(str(sqlite_corrupt), str(target_cli))
        self.assertNotIn('SYNTHETIC-A468-CORRUPT-SENTINEL', str(caught.exception))
        self.assertNotIn(PASSWORD_A, str(caught.exception))
        self.assertFalse(target_cli.exists())
        env = dict(os.environ)
        env['PYTHONPATH'] = str(ROOT)
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        for key in ('OPENAI_API_KEY', 'OPENAI_MODEL'):
            env[key] = ''
        result = subprocess.run(
            [sys.executable, '-m', 'corridor_lifeline.pilot_backup',
             'restore', '--backup-dir', str(sqlite_corrupt),
             '--target-dir', str(target_cli)],
            cwd=str(ROOT), env=env, text=True, capture_output=True,
            timeout=60)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, '')
        self.assertIn('Pilot database operation failed:', result.stderr)
        for marker in (PASSWORD_A, PASSWORD_B, EMAIL_A, EMAIL_B,
                       'SYNTHETIC-A468-CORRUPT-SENTINEL', 'Traceback',
                       str(sqlite_corrupt), str(target_cli)):
            self.assertNotIn(marker, result.stderr)
        self.assertFalse(target_cli.exists())
        # Good snapshot is intact and still restores after attempted refusals.
        good_target = self.root / 'good-restore'
        restored = pilot_backup.restore_pilot_data(
            str(backup_dir), str(good_target))
        self.assertEqual(restored['files'], receipt['files'])
        self.assertEqual(drill._database_fingerprint(
            good_target)['pilot.sqlite3']['integrity'], 'ok')
        auth = TenantAuthStore(
            str(good_target / 'auth.sqlite3'), iterations=1000,
            now=lambda: BASE_TS)
        try:
            self.assertEqual(auth.authenticate(EMAIL_A, PASSWORD_A)[1]
                             ['tenant_id'], ids['tenant_a'])
        finally:
            auth.close()


if __name__ == '__main__':
    unittest.main()

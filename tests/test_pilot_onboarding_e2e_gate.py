"""A506 pilot-gate end-to-end onboarding, export, delete/offboard proof tests.

Synthetic local/private SQLite only; no network, provider calls, email, real
people, secrets, deployment or package installs. **NOT YET READY FOR PILOTS**
retained.

Audit summary (existing modules/tests read-only first; none edited):
- Tenant onboarding: ``pilot_tenant_provisioning.TenantProvisioner.provision``
  creates a tenant + first admin with a one-time credential and
  ``tenant_access_state`` active; ``disable_tenant`` disables all active users,
  revokes sessions and marks the tenant disabled. Existing A466
  ``tests/test_pilot_onboarding_e2e.py`` covers invite/reset/MFA HTTP
  onboarding; A491 ``tests/test_pilot_tenant_suspension_gate.py`` covers
  disabled-tenant auth denial. This gate composes provisioning + disable in an
  end-to-end data lifecycle proof instead of duplicating those route/unit
  matrices.
- Sites: ``pilot_site_registry.PilotSiteRegistry`` creates/lists/decommissions
  own-tenant sites; records are retained (no delete API; SQLite triggers
  reject DELETE). Existing service wiring is in ``mining_server.py``; this test
  uses the same existing backend registry API directly to keep the focused
  gate fast on the tight SSD.
- Tanks: ``pilot_tank_registry.PilotTankRegistry`` creates/lists/decommissions
  own-tenant tanks; records are retained (no delete API).
- Readings/runway: ``pilot_data.PilotStore.insert_readings`` stores validated
  readings; ``fuel_ingestion.runway`` + ``pilot_options.build_runway_options``
  compute deterministic runway/options; ``PilotStore.delete_site_readings``
  hard-deletes one own-tenant site's readings with an atomic append-only
  ``data_deletion`` audit row and leaves auth/other data intact.
- Watcher/decision briefs: ``pilot_signal_watcher.PilotSignalWatcherRegistry``
  ingests deterministic synthetic notices with append-only audit events;
  ``pilot_decision_briefs.PilotDecisionBriefsRegistry`` proposes immutable
  decision brief records with append-only events. Neither module has a delete
  API and neither is yet wired into ``mining_server.py``/export/retention.
- Export: ``tenant_export_bundle.build_tenant_export_bundle`` exports
  own-tenant readings/feedback/document metadata/audit with SHA-256 manifest;
  ``fuel_ingestion.export_csv`` exports own-tenant readings CSV.
- Deletion/offboarding limit recorded honestly: there is no tenant-wide hard
  delete API for tenants, users, sites, tanks, watcher signals, decision briefs
  or audit rows; existing A476 ``tests/test_pilot_tenant_export_deletion_gate.py``
  and A186 ``tests/test_pilot_tenant_deletion_cascade.py`` already pin the
  dry-run deletion-request workflow and reading deletion cascade. This test
  proves the real available end-to-end path: decommission site/tank, hard-delete
  readings, then disable tenant so old tokens/credentials/principals fail and
  no active/export/cross-tenant residue remains, while retained records stay
  visible only to their own tenant (never to the other tenant) and retained
  tenant data is not accessible after offboarding.

This test creates ONLY synthetic fixtures through existing backend APIs;
assertions check expected deterministic values, tenant isolation and absence of
secrets/foreign markers in exports and reads. No production module,
``mining_server.py``, OpenAPI, CLI, frontend/UI, existing test or sibling row is
modified.
"""
import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
import unittest

from corridor_lifeline import (
    fuel_ingestion,
    pilot_decision_briefs,
    pilot_options,
    pilot_signal_watcher,
    pilot_site_registry,
    pilot_tank_registry,
    tenant_export_bundle,
)
from corridor_lifeline.feedback_loop import FeedbackStore
from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.pilot_tenant_provisioning import TenantProvisioner
from corridor_lifeline.tenant_audit import TenantAuditLog
from corridor_lifeline.tenant_auth import AuthError, TenantAuthStore

EMAIL_A = 'synthetic.a506.alpha@example.invalid'
EMAIL_B = 'synthetic.a506.bravo@example.invalid'
ACTOR_A = 'synthetic-a506-operator-alpha'
ACTOR_B = 'synthetic-a506-operator-bravo'
TENANT_A_NAME = 'Synthetic A506 Alpha Operator'
TENANT_B_NAME = 'Synthetic A506 Bravo Operator'
SITE_NAME_A = 'GATE-A506-ALPHA-SITE'
SITE_NAME_B = 'GATE-A506-BRAVO-SITE'
TANK_LABEL_A = 'GATE-A506-ALPHA-TANK'
TANK_LABEL_B = 'GATE-A506-BRAVO-TANK'
FEEDBACK_MARKER_A = 'GATE-A506-ALPHA-FEEDBACK'
FEEDBACK_MARKER_B = 'GATE-A506-BRAVO-FEEDBACK'
AUDIT_MARKER_A = 'GATE-A506-ALPHA-AUDIT'
AUDIT_MARKER_B = 'GATE-A506-BRAVO-AUDIT'
NOTICE_MARKER_A = 'GATE-A506-ALPHA-NOTICE'
NOTICE_MARKER_B = 'GATE-A506-BRAVO-NOTICE'
CORRIDOR_MARKER_A = 'GATE-A506-ALPHA-CORRIDOR'
CORRIDOR_MARKER_B = 'GATE-A506-BRAVO-CORRIDOR'
SIGNAL_MARKER_A = 'GATE-A506-ALPHA-SIGNAL'
SIGNAL_MARKER_B = 'GATE-A506-BRAVO-SIGNAL'
REGION = 'example-region-alpha'
TIMEZONE = 'Australia/Perth'
HEX_LETTERS = 'abcdef'


def _id_gen():
    """Deterministic prefix+24 lowercase-hex IDs using only a-f letters.

    Avoiding digit runs keeps synthetic IDs clear of the modules' phone-like
    9+ digit PII heuristic across watcher/decision/registry validation.
    """
    counter = [0]

    def generate(prefix):
        number = counter[0]
        counter[0] += 1
        chars = []
        for _ in range(24):
            chars.append(HEX_LETTERS[number % 6])
            number //= 6
        return prefix + ''.join(reversed(chars))

    return generate


def iso(value):
    return value.astimezone(timezone.utc).isoformat(timespec='seconds')


class PilotOnboardingE2EGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='a506-onboarding-gate-')
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name) / 'pilot-data'
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        with TenantProvisioner(
                self.data_dir, auth_iterations=1000) as provisioner:
            self.provision_a = provisioner.provision(
                TENANT_A_NAME, EMAIL_A)
            self.provision_b = provisioner.provision(
                TENANT_B_NAME, EMAIL_B)
        self.assertEqual(self.provision_a['status'], 'provisioned')
        self.assertEqual(self.provision_b['status'], 'provisioned')
        for result, email in ((self.provision_a, EMAIL_A),
                              (self.provision_b, EMAIL_B)):
            self.assertEqual(result['role'], 'admin')
            self.assertEqual(result['admin_email'], email)
            self.assertIs(result['credential_issued_once'], True)
            self.assertRegex(
                result['one_time_credential'], r'^otc_[A-Za-z0-9_-]{20,}$')
        self.tenant_a = self.provision_a['tenant_id']
        self.tenant_b = self.provision_b['tenant_id']
        self.assertNotEqual(self.tenant_a, self.tenant_b)
        self.credential_a = self.provision_a['one_time_credential']
        self.credential_b = self.provision_b['one_time_credential']

        self.auth = TenantAuthStore(
            str(self.data_dir / 'auth.sqlite3'), iterations=1000)
        self.addCleanup(self.auth.close)
        self.token_a, self.principal_a = self.auth.authenticate(
            EMAIL_A, self.credential_a)
        self.token_b, self.principal_b = self.auth.authenticate(
            EMAIL_B, self.credential_b)
        self.assertEqual(self.principal_a['tenant_id'], self.tenant_a)
        self.assertEqual(self.principal_b['tenant_id'], self.tenant_b)
        self.assertEqual(self.principal_a['role'], 'admin')
        self.assertEqual(self.principal_b['role'], 'admin')

        self.pilot_path = str(self.data_dir / 'pilot.sqlite3')
        self.pilot_store = PilotStore(self.pilot_path)
        self.addCleanup(self.pilot_store.close)
        self.feedback_store = FeedbackStore(self.pilot_path)
        self.addCleanup(self.feedback_store.close)
        self.tenant_audit = TenantAuditLog(self.pilot_path)
        self.addCleanup(self.tenant_audit.close)
        self.site_registry = pilot_site_registry.PilotSiteRegistry(
            self.pilot_path, id_generator=_id_gen())
        self.addCleanup(self.site_registry.close)
        self.tank_registry = pilot_tank_registry.PilotTankRegistry(
            self.pilot_path, id_generator=_id_gen(),
            now=lambda: self.now)
        self.addCleanup(self.tank_registry.close)
        self.watcher = pilot_signal_watcher.PilotSignalWatcherRegistry(
            self.pilot_path, now=lambda: self.now, id_generator=_id_gen())
        self.addCleanup(self.watcher.close)
        self.decision_briefs = (
            pilot_decision_briefs.PilotDecisionBriefsRegistry(
                self.pilot_path, now=lambda: self.now,
                id_generator=_id_gen()))
        self.addCleanup(self.decision_briefs.close)

    def _text(self, value):
        if isinstance(value, bytes):
            return value.decode('utf-8', errors='replace')
        if isinstance(value, str):
            return value
        return json.dumps(
            value, sort_keys=True, default=str, ensure_ascii=True)

    def _assert_absent(self, value, markers, *, message=''):
        text = self._text(value)
        for marker in markers:
            self.assertNotIn(
                str(marker), text,
                message or f'unexpected foreign marker present: {marker}')

    def _assert_present(self, value, markers, *, message=''):
        text = self._text(value)
        for marker in markers:
            self.assertIn(
                str(marker), text,
                message or f'expected own marker missing: {marker}')

    def _assert_no_secret_markers(self, value):
        text = self._text(value)
        for secret in (
                self.credential_a, self.credential_b, self.token_a,
                self.token_b, 'pbkdf2_sha256', 'password_hash',
                'token_hash'):
            self.assertNotIn(secret, text)

    def _reading_body(self, site_id, minutes_ago, level, *, capacity,
                      burn, reserve, delivery_hours=None, delivery_l=None,
                      confirmed=False):
        body = {
            'site_id': site_id,
            'measured_at': iso(self.now - timedelta(minutes=minutes_ago)),
            'tank_capacity_l': capacity,
            'fuel_level_l': level,
            'burn_lph': burn,
            'reserve_l': reserve,
        }
        if delivery_hours is not None:
            body.update({
                'next_delivery_at': iso(
                    self.now + timedelta(hours=delivery_hours)),
                'next_delivery_l': delivery_l,
                'delivery_confirmed': confirmed,
            })
        return body

    def _add_reading(self, tenant_id, actor, body):
        reading, errors = fuel_ingestion.validate_reading(body)
        self.assertEqual(errors, [], reading)
        stored = self.pilot_store.insert_readings(
            tenant_id, [reading], actor=actor, source='manual')
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]['reading']['tenant_id'], tenant_id)
        return stored[0]['reading']

    def _build_bundle(self, principal, generated_at=None):
        return tenant_export_bundle.build_tenant_export_bundle(
            principal,
            auth=self.auth,
            pilot_store=self.pilot_store,
            feedback_store=self.feedback_store,
            document_service=None,
            tenant_audit_log=self.tenant_audit,
            generated_at=generated_at or self.now,
        )

    def _compute_runway(self, tenant_id, site_id):
        latest = self.pilot_store.latest_reading(tenant_id, site_id)
        self.assertIsNotNone(latest)
        analysis = pilot_options.build_runway_options(
            latest, stale=False, future_clock_skew=False)
        return latest, fuel_ingestion.runway(latest), analysis

    def test_synthetic_onboarding_runway_watcher_decision_export_delete_offboard(self):
        # --- 1. Onboard sites and tanks through existing backend registries ---
        site_a = self.site_registry.create_site(
            self.tenant_a, name=SITE_NAME_A, region=REGION,
            timezone=TIMEZONE, storage_capacity_litres=400000,
            reserve_floor_litres=40000, actor=ACTOR_A, now=self.now)
        site_b = self.site_registry.create_site(
            self.tenant_b, name=SITE_NAME_B, region=REGION,
            timezone=TIMEZONE, storage_capacity_litres=600000,
            reserve_floor_litres=40000, actor=ACTOR_B, now=self.now)
        self.assertEqual(site_a['status'], 'active')
        self.assertEqual(site_b['status'], 'active')
        site_a_id = site_a['site_id']
        site_b_id = site_b['site_id']
        self.assertRegex(site_a_id, pilot_site_registry.SITE_ID_PATTERN)
        self.assertRegex(site_b_id, pilot_site_registry.SITE_ID_PATTERN)
        self.assertNotEqual(site_a_id, site_b_id)

        tank_a = self.tank_registry.create_tank(
            self.tenant_a, tank_label=TANK_LABEL_A, site_label=SITE_NAME_A,
            fuel_grade='diesel', capacity_litres=400000,
            current_level_litres=100000, actor=ACTOR_A, at=self.now)
        tank_b = self.tank_registry.create_tank(
            self.tenant_b, tank_label=TANK_LABEL_B, site_label=SITE_NAME_B,
            fuel_grade='diesel', capacity_litres=600000,
            current_level_litres=220000, actor=ACTOR_B, at=self.now)
        tank_a_id = tank_a['tank_id']
        tank_b_id = tank_b['tank_id']
        self.assertEqual(tank_a['status'], 'active')
        self.assertEqual(tank_b['status'], 'active')
        self.assertNotEqual(tank_a_id, tank_b_id)

        listed_sites_a = self.site_registry.list_sites(self.tenant_a)
        self.assertEqual([row['site_id'] for row in listed_sites_a],
                         [site_a_id])
        self.assertEqual(len(self.site_registry.list_events(
            self.tenant_a, site_id=site_a_id)), 1)

        # --- 2. Seed synthetic readings and compute deterministic runway ---
        reading_a_old = self._add_reading(
            self.tenant_a, EMAIL_A,
            self._reading_body(
                site_a_id, 5, 96000, capacity=400000, burn=2000,
                reserve=40000))
        reading_a_latest = self._add_reading(
            self.tenant_a, EMAIL_A,
            self._reading_body(
                site_a_id, 2, 100000, capacity=400000, burn=2000,
                reserve=40000, delivery_hours=4, delivery_l=50000,
                confirmed=True))
        reading_ids_a = [reading_a_old['id'], reading_a_latest['id']]

        reading_b_old = self._add_reading(
            self.tenant_b, EMAIL_B,
            self._reading_body(
                site_b_id, 5, 200000, capacity=600000, burn=4000,
                reserve=40000))
        reading_b_latest = self._add_reading(
            self.tenant_b, EMAIL_B,
            self._reading_body(
                site_b_id, 2, 220000, capacity=600000, burn=4000,
                reserve=40000, delivery_hours=6, delivery_l=60000,
                confirmed=True))
        reading_ids_b = [reading_b_old['id'], reading_b_latest['id']]

        # --- 3. Compute deterministic runway + options from the stored reading ---
        latest_a, runway_a, analysis_a = self._compute_runway(
            self.tenant_a, site_a_id)
        self.assertEqual(latest_a['id'], reading_ids_a[-1])
        self.assertEqual(runway_a['hours_to_reserve'], 30.0)
        self.assertEqual(runway_a['hours_to_empty'], 50.0)
        self.assertEqual(
            runway_a['hours_to_reserve_with_confirmed_delivery'], 55.0)
        self.assertTrue(runway_a['assumptions']['confirmed_delivery_counted'])
        self.assertIn('options', analysis_a)
        self.assertIn('items', analysis_a['options'])
        self.assertTrue(analysis_a['options']['items'])
        self.assertIn('30.0', analysis_a['headline'])

        latest_b, runway_b, analysis_b = self._compute_runway(
            self.tenant_b, site_b_id)
        self.assertEqual(latest_b['id'], reading_ids_b[-1])
        self.assertEqual(runway_b['hours_to_reserve'], 45.0)
        self.assertEqual(runway_b['hours_to_empty'], 55.0)
        self.assertEqual(
            runway_b['hours_to_reserve_with_confirmed_delivery'], 60.0)
        self.assertIn('items', analysis_b['options'])
        self.assertTrue(analysis_b['options']['items'])

        # Cross-tenant runway/readings lookups are empty own-tenant views.
        self.assertIsNone(self.pilot_store.latest_reading(
            self.tenant_b, site_a_id))
        self.assertEqual(self.pilot_store.list_readings(
            self.tenant_b, site_id=site_a_id), [])
        self.assertEqual(self.pilot_store.list_readings(
            self.tenant_a, site_id=site_a_id)[0]['id'],
            reading_ids_a[-1])

        # --- 4. Raise tenant-scoped watcher and decision-brief records ---
        signal_a = self.watcher.ingest_deterministic(
            self.tenant_a, 'unstructured_notice', {
                'source_id': 'a506-alpha-notice',
                'title': NOTICE_MARKER_A,
                'corridor_label': CORRIDOR_MARKER_A,
                'route_label': 'a506 alpha route',
                'text': (
                    f'{NOTICE_MARKER_A} escorted-only movement and shoulder '
                    'scouring at synthetic alpha corridor'),
                'observed_at': iso(self.now - timedelta(hours=1)),
                'severity': 'high',
            }, source_label='synthetic_fixture',
            licence_label='synthetic_test_only', actor=ACTOR_A, at=self.now)
        signal_b = self.watcher.ingest_deterministic(
            self.tenant_b, 'unstructured_notice', {
                'source_id': 'a506-bravo-notice',
                'title': NOTICE_MARKER_B,
                'corridor_label': CORRIDOR_MARKER_B,
                'route_label': 'a506 bravo route',
                'text': (
                    f'{NOTICE_MARKER_B} escorted-only movement and shoulder '
                    'scouring at synthetic bravo corridor'),
                'observed_at': iso(self.now - timedelta(hours=1)),
                'severity': 'high',
            }, source_label='synthetic_fixture',
            licence_label='synthetic_test_only', actor=ACTOR_B, at=self.now)
        signal_a_id = signal_a['signal_id']
        signal_b_id = signal_b['signal_id']
        self.assertEqual(signal_a['tenant_id'], self.tenant_a)
        self.assertEqual(signal_b['tenant_id'], self.tenant_b)
        self.assertEqual(signal_a['state'], 'detected')
        self.assertEqual(signal_b['state'], 'detected')
        self.assertNotEqual(signal_a_id, signal_b_id)
        self.assertEqual(len(signal_a['fingerprint']), 64)

        decision_a = self.decision_briefs.propose_decision(
            self.tenant_a,
            signal={
                'code': 'low_fuel_reserve',
                'label': SIGNAL_MARKER_A,
                'site_id': site_a_id,
                'observed_at': self.now,
                'severity': 'high',
                'source_label': 'synthetic',
            },
            forecast={
                'model_label': 'a506_synthetic_model',
                'p50_hours': 12.0,
                'p80_hours': 24.0,
            },
            runway={
                'measured_at': self.now - timedelta(minutes=2),
                'hours_to_reserve': 30.0,
                'safety_buffer_hours': 6.0,
            },
            moves=[
                {
                    'code': 'bring_delivery_forward',
                    'label': 'Bring delivery forward',
                    'modelled_cost': 500.0,
                    'modelled_lead_time_hours': 2.0,
                    'modelled_hours_gained': 12.0,
                    'cost_unit_label': 'synthetic_aud',
                },
                {
                    'code': 'reduce_burn',
                    'label': 'Reduce burn',
                    'modelled_cost': 0.0,
                    'modelled_lead_time_hours': 0.5,
                    'modelled_hours_gained': 6.0,
                },
            ],
            actor=ACTOR_A, at=self.now)
        decision_b = self.decision_briefs.propose_decision(
            self.tenant_b,
            signal={
                'code': 'low_fuel_reserve',
                'label': SIGNAL_MARKER_B,
                'site_id': site_b_id,
                'observed_at': self.now,
                'severity': 'high',
                'source_label': 'synthetic',
            },
            forecast={
                'model_label': 'a506_synthetic_model',
                'p50_hours': 18.0,
                'p80_hours': 36.0,
            },
            runway={
                'measured_at': self.now - timedelta(minutes=2),
                'hours_to_reserve': 45.0,
                'safety_buffer_hours': 6.0,
            },
            moves=[{
                'code': 'reduce_burn',
                'label': 'Reduce burn',
                'modelled_cost': 0.0,
                'modelled_lead_time_hours': 0.5,
                'modelled_hours_gained': 6.0,
            }],
            actor=ACTOR_B, at=self.now)
        decision_a_id = decision_a['decision_id']
        decision_b_id = decision_b['decision_id']
        self.assertEqual(decision_a['status'], 'proposed')
        self.assertEqual(decision_b['status'], 'proposed')
        self.assertEqual(decision_a['tenant_id'], self.tenant_a)
        self.assertEqual(decision_b['tenant_id'], self.tenant_b)
        self.assertIs(decision_a['brief']['approval_required'], True)
        self.assertEqual(decision_a['brief']['runway'][
            'breach_timing_vs_forecast'], 'after_p80')
        self.assertEqual(decision_b['brief']['runway'][
            'breach_timing_vs_forecast'], 'after_p80')
        self.assertNotEqual(decision_a_id, decision_b_id)
        self.assertEqual(len(self.decision_briefs.list_events(
            self.tenant_a, decision_id=decision_a_id)), 1)

        # --- 5. Seed feedback + tenant audit markers and prove export isolation ---
        feedback_a = self.feedback_store.create_feedback(
            self.tenant_a,
            {'category': 'bug', 'title': FEEDBACK_MARKER_A,
             'message': f'{FEEDBACK_MARKER_A} synthetic onboarding feedback'},
            actor=EMAIL_A)
        feedback_b = self.feedback_store.create_feedback(
            self.tenant_b,
            {'category': 'feature', 'title': FEEDBACK_MARKER_B,
             'message': f'{FEEDBACK_MARKER_B} synthetic onboarding feedback'},
            actor=EMAIL_B)
        self.tenant_audit.append(
            self.tenant_a, ACTOR_A, 'onboarding_proof',
            entity_id=AUDIT_MARKER_A,
            detail={'note': f'{AUDIT_MARKER_A} synthetic onboarding audit'})
        self.tenant_audit.append(
            self.tenant_b, ACTOR_B, 'onboarding_proof',
            entity_id=AUDIT_MARKER_B,
            detail={'note': f'{AUDIT_MARKER_B} synthetic onboarding audit'})
        self.assertEqual(feedback_a['tenant_id'], self.tenant_a)
        self.assertEqual(feedback_b['tenant_id'], self.tenant_b)

        markers_a = (
            self.tenant_a, EMAIL_A, site_a_id, tank_a_id, signal_a_id,
            decision_a_id, *reading_ids_a, SITE_NAME_A, TANK_LABEL_A,
            FEEDBACK_MARKER_A, AUDIT_MARKER_A, NOTICE_MARKER_A,
            CORRIDOR_MARKER_A, SIGNAL_MARKER_A,
        )
        markers_b = (
            self.tenant_b, EMAIL_B, site_b_id, tank_b_id, signal_b_id,
            decision_b_id, *reading_ids_b, SITE_NAME_B, TANK_LABEL_B,
            FEEDBACK_MARKER_B, AUDIT_MARKER_B, NOTICE_MARKER_B,
            CORRIDOR_MARKER_B, SIGNAL_MARKER_B,
        )

        export_a_csv = fuel_ingestion.export_csv(
            self.pilot_store.export_readings(self.tenant_a))
        rows_a, row_errors = fuel_ingestion.parse_csv(export_a_csv)
        self.assertEqual(row_errors, [])
        self.assertEqual(len(rows_a), 2)
        self.assertEqual({row['site_id'] for row in rows_a}, {site_a_id})
        self._assert_absent(export_a_csv, markers_b)
        self._assert_no_secret_markers(export_a_csv)
        export_b_csv = fuel_ingestion.export_csv(
            self.pilot_store.export_readings(self.tenant_b))
        rows_b, row_errors = fuel_ingestion.parse_csv(export_b_csv)
        self.assertEqual(row_errors, [])
        self.assertEqual(len(rows_b), 2)
        self.assertEqual({row['site_id'] for row in rows_b}, {site_b_id})
        self._assert_absent(export_b_csv, markers_a)
        self._assert_no_secret_markers(export_b_csv)

        bundle_a = self._build_bundle(self.principal_a, self.now)
        bundle_b = self._build_bundle(self.principal_b, self.now)
        self.assertEqual(bundle_a['manifest']['tenant_id'], self.tenant_a)
        self.assertEqual(bundle_b['manifest']['tenant_id'], self.tenant_b)
        self.assertEqual(bundle_a['manifest']['counts']['readings'], 2)
        self.assertEqual(bundle_a['manifest']['counts']['feedback'], 1)
        self.assertEqual(bundle_a['manifest']['counts']['documents'], 0)
        self.assertEqual(bundle_b['manifest']['counts']['readings'], 2)
        self.assertEqual(bundle_b['manifest']['counts']['feedback'], 1)
        self.assertEqual(bundle_b['manifest']['counts']['documents'], 0)
        bytes_a = b''.join(bundle_a['files'].values())
        bytes_b = b''.join(bundle_b['files'].values())
        self._assert_present(bytes_a, (
            site_a_id, FEEDBACK_MARKER_A, AUDIT_MARKER_A))
        self._assert_absent(bytes_a, markers_b)
        self._assert_no_secret_markers(bytes_a)
        self._assert_present(bytes_b, (
            site_b_id, FEEDBACK_MARKER_B, AUDIT_MARKER_B))
        self._assert_absent(bytes_b, markers_a)
        self._assert_no_secret_markers(bytes_b)
        with self.assertRaises(AuthError):
            self._build_bundle(
                {**self.principal_a, 'tenant_id': self.tenant_b}, self.now)

        # Cross-tenant reads before deletion are isolated at every surface.
        self.assertIsNone(self.site_registry.get_site(
            self.tenant_b, site_a_id))
        self.assertIsNone(self.tank_registry.get_tank(
            self.tenant_b, tank_a_id))
        self.assertIsNone(self.watcher.get_signal(
            self.tenant_b, signal_a_id))
        self.assertIsNone(self.decision_briefs.get_decision(
            self.tenant_b, decision_a_id))
        self.assertEqual(
            self.decision_briefs.list_events(
                self.tenant_b, decision_id=decision_a_id), [])
        self.assertEqual(
            self.watcher.list_events(self.tenant_b, signal_id=signal_a_id),
            [])
        self._assert_absent(self.site_registry.list_sites(self.tenant_b),
                            markers_a)
        self._assert_absent(self.site_registry.list_events(self.tenant_b),
                            markers_a)
        self._assert_absent(self.tank_registry.list_tanks(self.tenant_b),
                            markers_a)
        self._assert_absent(self.tank_registry.list_history(self.tenant_b),
                            markers_a)
        self._assert_absent(self.watcher.list_signals(self.tenant_b),
                            markers_a)
        self._assert_absent(self.watcher.list_events(self.tenant_b),
                            markers_a)
        self._assert_absent(self.decision_briefs.list_decisions(
            self.tenant_b), markers_a)
        self._assert_absent(self.decision_briefs.list_events(self.tenant_b),
                            markers_a)

        # --- 6. Delete/offboard: decommission site/tank, delete readings, disable tenant ---
        decommissioned_a = self.site_registry.decommission_site(
            self.tenant_a, site_a_id, actor=ACTOR_A,
            reason='A506 synthetic offboarding', now=self.now)
        self.assertEqual(decommissioned_a['status'], 'decommissioned')
        self.assertEqual(decommissioned_a['site_id'], site_a_id)
        self.assertEqual(
            self.site_registry.get_site(
                self.tenant_a, site_a_id)['status'], 'decommissioned')
        tank_decommissioned_a = self.tank_registry.decommission_tank(
            self.tenant_a, tank_a_id, actor=ACTOR_A,
            reason='A506 synthetic offboarding', at=self.now)
        self.assertEqual(tank_decommissioned_a['status'], 'decommissioned')

        deleted_count = self.pilot_store.delete_site_readings(
            self.tenant_a, site_a_id, actor=EMAIL_A)
        self.assertEqual(deleted_count, 2)
        self.assertEqual(self.pilot_store.list_readings(self.tenant_a), [])
        self.assertEqual(self.pilot_store.list_sites(self.tenant_a), [])
        self.assertEqual(self.pilot_store.export_readings(self.tenant_a), [])
        self.assertEqual(self.pilot_store.delete_site_readings(
            self.tenant_a, site_a_id, actor=EMAIL_A), 0)
        deletion_audit = [
            row for row in self.pilot_store.list_audit(
                self.tenant_a, limit=500)
            if row.get('action') == 'data_deletion'
        ]
        self.assertEqual(len(deletion_audit), 1)
        self.assertEqual(deletion_audit[0].get('entity_id'), site_a_id)
        self.assertTrue(self.pilot_store.verify_audit_chain()['ok'])
        self.assertTrue(self.tenant_audit.verify_chain()['ok'])
        self.assertTrue(self.auth.verify_audit_chain()['ok'])

        # No deleted-reading residue in A's own active surfaces before disable.
        residue_csv = fuel_ingestion.export_csv(
            self.pilot_store.export_readings(self.tenant_a))
        residue_lines = residue_csv.strip().splitlines()
        self.assertEqual(len(residue_lines), 1)
        self.assertTrue(residue_lines[0].startswith('site_id,'))
        self.assertNotIn(site_a_id, residue_csv)
        self.assertEqual(self.pilot_store.list_sites(self.tenant_a), [])
        self.assertIsNone(self.pilot_store.latest_reading(
            self.tenant_a, site_a_id))
        self.assertIsNone(self.pilot_store.get_reading(reading_ids_a[-1]))
        # B's data is untouched by A's deletion.
        self.assertEqual(
            {row['id'] for row in self.pilot_store.list_readings(
                self.tenant_b, limit=500)},
            set(reading_ids_b))
        export_b_after = fuel_ingestion.export_csv(
            self.pilot_store.export_readings(self.tenant_b))
        self._assert_present(export_b_after, (site_b_id,))
        self._assert_absent(export_b_after, markers_a)

        # Offboard tenant A through the existing provisioning control plane.
        with TenantProvisioner(
                self.data_dir, auth_iterations=1000) as provisioner:
            disabled = provisioner.disable_tenant(self.tenant_a)
            self.assertEqual(disabled['status'], 'disabled')
            self.assertEqual(disabled['tenant_id'], self.tenant_a)
            self.assertIs(disabled['dry_run'], False)
            self.assertIs(disabled['already_disabled'], False)
            self.assertGreaterEqual(disabled['users_disabled'], 1)
            self.assertGreaterEqual(disabled['sessions_revoked'], 1)
            self.assertEqual(
                provisioner.tenant_status(self.tenant_a), 'disabled')
            self.assertEqual(
                provisioner.tenant_status(self.tenant_b), 'active')

        # Old tenant A token, credentials and principal are rejected.
        with self.assertRaises(AuthError):
            self.auth.resolve_session(self.token_a)
        with self.assertRaises(AuthError):
            self.auth.authenticate(EMAIL_A, self.credential_a)
        with self.assertRaises(AuthError):
            self.auth.require_tenant(self.principal_a, self.tenant_a)
        with self.assertRaises(AuthError):
            self._build_bundle(self.principal_a, self.now)

        # B remains active and can still operate after A offboarding.
        resolved_b = self.auth.resolve_session(self.token_b)
        self.assertEqual(resolved_b['tenant_id'], self.tenant_b)
        b_after_readings = self.pilot_store.list_readings(
            self.tenant_b, limit=500)
        self.assertEqual(len(b_after_readings), 2)
        self.assertEqual(
            fuel_ingestion.runway(
                self.pilot_store.latest_reading(
                    self.tenant_b, site_b_id))['hours_to_reserve'],
            45.0)
        b_after_export = fuel_ingestion.export_csv(
            self.pilot_store.export_readings(self.tenant_b))
        self._assert_present(b_after_export, (site_b_id,))
        self._assert_absent(b_after_export, markers_a)
        b_after_bundle = self._build_bundle(self.principal_b, self.now)
        self._assert_absent(
            b''.join(b_after_bundle['files'].values()), markers_a)
        extra_b = self._add_reading(
            self.tenant_b, EMAIL_B,
            self._reading_body(
                site_b_id, 1, 224000, capacity=600000, burn=4000,
                reserve=40000))
        self.assertEqual(extra_b['tenant_id'], self.tenant_b)
        self.assertEqual(len(self.pilot_store.list_readings(
            self.tenant_b, limit=500)), 3)

        # Retained records still exist for tenant A (honest limit: no hard
        # tenant-wide delete for these modules) but are inaccessible to A's
        # disabled auth and completely invisible through tenant B's APIs.
        retained_site = self.site_registry.get_site(
            self.tenant_a, site_a_id)
        self.assertEqual(retained_site['status'], 'decommissioned')
        retained_tank = self.tank_registry.get_tank(
            self.tenant_a, tank_a_id)
        self.assertEqual(retained_tank['status'], 'decommissioned')
        self.assertIsNotNone(self.watcher.get_signal(
            self.tenant_a, signal_a_id))
        self.assertIsNotNone(self.decision_briefs.get_decision(
            self.tenant_a, decision_a_id))
        self.assertEqual(self.pilot_store.list_readings(
            self.tenant_a), [])

        for value in (
            self.site_registry.list_sites(self.tenant_b),
            self.site_registry.list_events(self.tenant_b),
            self.tank_registry.list_tanks(self.tenant_b),
            self.tank_registry.list_history(self.tenant_b),
            self.watcher.list_signals(self.tenant_b),
            self.watcher.list_events(self.tenant_b),
            self.decision_briefs.list_decisions(self.tenant_b),
            self.decision_briefs.list_events(self.tenant_b),
            self.pilot_store.list_readings(self.tenant_b, limit=500),
            self.pilot_store.list_audit(self.tenant_b, limit=500),
            self.tenant_audit.query(self.tenant_b, limit=500),
            self.auth.audit_for_tenant(self.tenant_b, 500),
            b_after_export,
            b''.join(b_after_bundle['files'].values()),
        ):
            self._assert_absent(value, markers_a)
        self._assert_absent(
            self.tenant_audit.query(self.tenant_b, limit=500),
            (self.tenant_a, EMAIL_A, AUDIT_MARKER_A))
        self.assertIsNone(self.tank_registry.get_tank(
            self.tenant_b, tank_a_id))
        self.assertIsNone(self.watcher.get_signal(
            self.tenant_b, signal_a_id))
        self.assertIsNone(self.decision_briefs.get_decision(
            self.tenant_b, decision_a_id))
        self.assertIsNone(self.site_registry.get_site(
            self.tenant_b, site_a_id))
        self.assertIsNone(self.pilot_store.get_reading(reading_ids_a[-1]))


if __name__ == '__main__':
    unittest.main()

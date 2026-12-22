"""A476 pilot-gate proof: tenant data export and deletion/offboarding.

BACKEND/TESTS ONLY, synthetic local SQLite + loopback HTTP only. No production
module, ``mining_server.py`` route, OpenAPI, CLI or existing test was edited.
**NOT YET READY FOR PILOTS** retained.

Audit summary (what actually exists on origin/main before this lane):
- Export HTTP route: ``GET /api/pilot/export.csv`` and
  ``GET /api/pilot/sites/{site_id}/export.csv`` export own-tenant readings CSV
  only, derived from the authenticated session tenant.
- Export bundle: ``tenant_export_bundle.build_tenant_export_bundle`` builds an
  in-memory own-tenant bundle (readings/feedback/document metadata/audit CSVs
  + manifest/checksums); it is a service/library primitive, not wired into an
  HTTP route or CLI command.
- Export request registry: ``pilot_export_requests`` + ``MiningService``
  methods track tenant-scoped planning metadata only; manifest plan has
  ``content_included=False``/``actual_export_performed=False`` and never
  contains customer data.
- Deletion HTTP route: only ``DELETE /api/pilot/sites/{site_id}/readings``
  hard-deletes own-tenant readings for one site (`pilot_data.py`), leaving
  sessions/accounts/audit intact.
- Retention execution: ``pilot_retention.build_retention_plan`` /
  ``execute_retention_plan`` can delete own-tenant expired readings/feedback/
  documents with an explicit policy; not wired to HTTP/CLI and never deletes
  auth accounts/sessions/audits.
- Deletion requests: ``pilot_deletion_requests`` + ``MiningService`` methods
  are tenant-scoped dry-run workflow state/events only; ``execution_status``
  always reports ``dry_run=True, deletion_performed=False``. No executor is
  wired and no tenant-wide deletion exists.
- Per-user offboarding: ``TenantAuthStore.disable_user`` /
  ``reset_password`` (operator ``pilot_admin`` CLI) revoke one user's sessions
  and block/change that user's credentials; ``enable_user`` can reverse a
  disable, and account/tenant rows remain.

GATE GAP recorded in the A476 DONE entry: there is no tenant-wide
deletion/offboarding/account-closure route, CLI command, service method or
tenant disabled state, so "deleted-tenant credentials/sessions no longer
authenticate" cannot be proven for a deleted tenant; the tests below prove the
existing tenant-scoped primitives and pin the absent surfaces as explicit gate
gaps instead of inventing behaviour. Deterministic synthetic fixtures only;
no real people, customers, emails, secrets, provider calls, deployment or
package installs.
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
import hashlib
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import pilot_admin, pilot_retention, tenant_export_bundle
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_document_ingestion import DocumentIngestionService
from corridor_lifeline.tenant_auth import AuthError, TenantAuthStore

ROOT = Path(__file__).resolve().parents[1]
ACCESS_TOKEN = 'r' * 32
EMAIL_A = 'synthetic.a476.alpha@example.invalid'
EMAIL_B = 'synthetic.a476.bravo@example.invalid'
PASSWORD_A = 'synthetic-a476-alpha-password-1'
PASSWORD_B = 'synthetic-a476-bravo-password-2'
SITE_SHARED = 'synthetic-a476-shared-site'
SITE_A = 'synthetic-a476-alpha-site'
SITE_B = 'synthetic-a476-bravo-site'
MSG_FB_A = 'synthetic-a476-alpha-feedback-message'
MSG_FB_B = 'synthetic-a476-bravo-feedback-message'
DOC_A = 'synthetic-a476-alpha.csv'
DOC_B = 'synthetic-a476-bravo.csv'
CELL_A = 'GATE-A476-ALPHA-CELL'
CELL_B = 'GATE-A476-BRAVO-CELL'
AUDIT_A = 'GATE-A476-ALPHA-AUDIT-ENTITY'
AUDIT_B = 'GATE-A476-BRAVO-AUDIT-ENTITY'
PROTECTED_MESSAGE = 'Sign in with a pilot account to continue.'


class PilotTenantExportDeletionGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(self.tmp.name, ACCESS_TOKEN,
                                     auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0),
                                          self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.host = self.base.split('//', 1)[1]
        self.docs = DocumentIngestionService()
        self.world = self._seed_world()
        self.cookie_a = self._login(EMAIL_A, PASSWORD_A,
                                    self.world['tenant_a'])
        self.cookie_b = self._login(EMAIL_B, PASSWORD_B,
                                    self.world['tenant_b'])
        self.token_a = self.cookie_a.split('=', 1)[1]
        self.token_b = self.cookie_b.split('=', 1)[1]
        self.principal_a = self.service.auth.resolve_session(self.token_a)
        self.principal_b = self.service.auth.resolve_session(self.token_b)

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def _seed_world(self):
        service = self.service
        tenant_a = service.auth.create_tenant(
            'Synthetic A476 Alpha Operator')
        tenant_b = service.auth.create_tenant(
            'Synthetic A476 Bravo Operator')
        service.auth.create_user(tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        service.auth.create_user(tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        measured_at = (
            datetime.now(timezone.utc) - timedelta(minutes=10)
        ).isoformat()

        def reading(site_id, fuel_level_l):
            return {
                'site_id': site_id,
                'measured_at': measured_at,
                'tank_capacity_l': 500000,
                'fuel_level_l': fuel_level_l,
                'burn_lph': 4200,
                'reserve_l': 50000,
            }

        stored_a = service.pilot_store.insert_readings(
            tenant_a,
            [reading(SITE_A, 181000), reading(SITE_SHARED, 185000)],
            actor=EMAIL_A, source='manual')
        stored_b = service.pilot_store.insert_readings(
            tenant_b,
            [reading(SITE_B, 219000), reading(SITE_SHARED, 220000)],
            actor=EMAIL_B, source='manual')

        feedback_a = service.feedback_store.create_feedback(
            tenant_a,
            {'category': 'bug', 'title': 'Synthetic A476 Alpha Feedback',
             'message': MSG_FB_A},
            actor=EMAIL_A)['id']
        feedback_b = service.feedback_store.create_feedback(
            tenant_b,
            {'category': 'feature', 'title': 'Synthetic A476 Bravo Feedback',
             'message': MSG_FB_B},
            actor=EMAIL_B)['id']

        docs_a = self.docs.ingest(
            tenant_a, DOC_A,
            f'site_id,fuel_level_l\n{CELL_A},100\n'.encode('utf-8'),
            content_type='text/csv', actor=EMAIL_A)
        docs_b = self.docs.ingest(
            tenant_b, DOC_B,
            f'site_id,fuel_level_l\n{CELL_B},100\n'.encode('utf-8'),
            content_type='text/csv', actor=EMAIL_B)
        self.assertTrue(docs_a['ok'], docs_a)
        self.assertTrue(docs_b['ok'], docs_b)

        service.tenant_audit.append(
            tenant_a, EMAIL_A, 'data_import', entity_id=AUDIT_A,
            detail={'note': 'synthetic a476 alpha audit'})
        service.tenant_audit.append(
            tenant_b, EMAIL_B, 'data_import', entity_id=AUDIT_B,
            detail={'note': 'synthetic a476 bravo audit'})

        return {
            'tenant_a': tenant_a,
            'tenant_b': tenant_b,
            'reading_a': stored_a[0]['reading']['id'],
            'reading_shared_a': stored_a[1]['reading']['id'],
            'reading_b': stored_b[0]['reading']['id'],
            'reading_shared_b': stored_b[1]['reading']['id'],
            'feedback_a': feedback_a,
            'feedback_b': feedback_b,
            'doc_a': docs_a['upload_id'],
            'doc_b': docs_b['upload_id'],
            'doc_count_a': self.docs.count_uploads(tenant_a),
            'doc_count_b': self.docs.count_uploads(tenant_b),
        }

    def _markers_a(self):
        w = self.world
        return (
            w['tenant_a'], EMAIL_A, SITE_A, w['reading_a'],
            w['reading_shared_a'], w['feedback_a'], MSG_FB_A, DOC_A, CELL_A,
            AUDIT_A,
        )

    def _markers_b(self):
        w = self.world
        return (
            w['tenant_b'], EMAIL_B, SITE_B, w['reading_b'],
            w['reading_shared_b'], w['feedback_b'], MSG_FB_B, DOC_B, CELL_B,
            AUDIT_B,
        )

    def _assert_absent(self, value, markers):
        if isinstance(markers, str):
            markers = (markers,)
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        for marker in markers:
            self.assertNotIn(marker, text)

    def _request(self, method, path, *, cookie='', body=None, raw=None,
                 content_type='application/json'):
        headers = {
            'Host': self.host,
            'Origin': self.base,
            'X-AtlasIQ-Token': self.service.csrf,
        }
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw
            if content_type:
                headers['Content-Type'] = content_type
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            if content_type:
                headers['Content-Type'] = content_type
        elif method in ('POST', 'DELETE'):
            data = b''
        request = Request(self.base + path, data=data, headers=headers,
                          method=method)
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        raw_response = response.read()
        if 'json' in (response.headers.get('Content-Type') or ''):
            payload = json.loads(raw_response)
        else:
            payload = raw_response.decode('utf-8')
        return response.status, payload, response.headers

    def _login(self, email, password, expected_tenant):
        status, payload, headers = self._request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password}, cookie='')
        self.assertEqual(status, 200, payload.get('error'))
        self.assertEqual(payload['principal']['tenant_id'], expected_tenant)
        return headers['Set-Cookie'].split(';', 1)[0]

    def _build_bundle(self, principal, generated_at):
        return tenant_export_bundle.build_tenant_export_bundle(
            principal,
            auth=self.service.auth,
            pilot_store=self.service.pilot_store,
            feedback_store=self.service.feedback_store,
            document_service=self.docs,
            tenant_audit_log=self.service.tenant_audit,
            generated_at=generated_at,
        )

    def test_export_http_bundle_and_request_registry_are_own_tenant_only(self):
        w = self.world
        # HTTP all-sites export: own rows only; caller-supplied tenant_id is
        # ignored (tenant comes only from the authenticated session).
        status, csv_a, headers = self._request(
            'GET', f'/api/pilot/export.csv?tenant_id={w["tenant_b"]}',
            cookie=self.cookie_a)
        self.assertEqual(status, 200)
        self.assertIn('text/csv', headers.get('Content-Type', ''))
        self.assertIn(SITE_A, csv_a)
        self.assertIn(SITE_SHARED, csv_a)
        self.assertIn('181000', csv_a)
        self.assertIn('185000', csv_a)
        self._assert_absent(csv_a, self._markers_b())
        self.assertNotIn('219000', csv_a)
        self.assertNotIn('220000', csv_a)

        # Cross-tenant site export is a generic 404; own site export succeeds.
        status, denied, _ = self._request(
            'GET', f'/api/pilot/sites/{SITE_B}/export.csv',
            cookie=self.cookie_a)
        self.assertEqual(status, 404, denied)
        self.assertEqual(denied['error'],
                         'No ingested readings found for export')
        self._assert_absent(denied, self._markers_b())
        status, csv_b, _ = self._request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_b)
        self.assertEqual(status, 200)
        self.assertIn(SITE_B, csv_b)
        self.assertIn('219000', csv_b)
        self.assertIn('220000', csv_b)
        self._assert_absent(csv_b, self._markers_a())
        self.assertNotIn('181000', csv_b)
        self.assertNotIn('185000', csv_b)

        # In-memory tenant export bundle (A297 library primitive) exports the
        # own tenant's readings/feedback/document metadata/audit only.
        generated = datetime(2026, 12, 23, 0, 0, 0, tzinfo=timezone.utc)
        bundle_a = self._build_bundle(self.principal_a, generated)
        self.assertEqual(bundle_a['manifest']['tenant_id'], w['tenant_a'])
        self.assertEqual(bundle_a['manifest']['counts']['readings'], 2)
        self.assertEqual(bundle_a['manifest']['counts']['feedback'], 1)
        self.assertEqual(bundle_a['manifest']['counts']['documents'], 1)
        self.assertEqual(
            hashlib.sha256(bundle_a['files'][
                tenant_export_bundle.MANIFEST_FILENAME]).hexdigest(),
            bundle_a['manifest_sha256'])
        combined_a = b''.join(bundle_a['files'].values())
        for marker in self._markers_b():
            self.assertNotIn(marker.encode('utf-8'), combined_a, marker)
        for marker in (SITE_A, MSG_FB_A, DOC_A, AUDIT_A):
            self.assertIn(marker.encode('utf-8'), combined_a, marker)
        # Extracted cell text is not exported by the metadata-only documents CSV.
        self.assertNotIn(CELL_A.encode('utf-8'), combined_a)

        bundle_b = self._build_bundle(self.principal_b, generated)
        self.assertEqual(bundle_b['manifest']['tenant_id'], w['tenant_b'])
        combined_b = b''.join(bundle_b['files'].values())
        for marker in self._markers_a():
            self.assertNotIn(marker.encode('utf-8'), combined_b, marker)
        for marker in (SITE_B, MSG_FB_B, DOC_B, AUDIT_B):
            self.assertIn(marker.encode('utf-8'), combined_b, marker)

        # Tampering the principal tenant to the other tenant cannot export it.
        forged = {**self.principal_a, 'tenant_id': w['tenant_b']}
        with self.assertRaises(AuthError):
            self._build_bundle(forged, generated)

        # Export-request service workflow is tenant-scoped metadata only.
        request_a, status = self.service.pilot_request_export(
            self.principal_a, datasets=['readings'], duration_seconds=3600)
        self.assertEqual(status, 201)
        request_id = request_a['request_id']
        self.assertEqual(request_a['tenant_id'], w['tenant_a'])
        self.assertEqual(request_a['status'], 'requested')
        self.assertIsNone(request_a['manifest_plan'])
        denied_b, status = self.service.pilot_get_export_request(
            self.principal_b, request_id)
        self.assertEqual(status, 404, denied_b)
        self.assertEqual(denied_b['error'], 'Export request not found')
        denied_b, status = self.service.pilot_cancel_export_request(
            self.principal_b, request_id)
        self.assertEqual(status, 404, denied_b)
        self.assertEqual(denied_b['error'], 'Export request not found')
        listed_b, status = self.service.pilot_list_export_requests(
            self.principal_b)
        self.assertEqual(status, 200)
        self.assertEqual(listed_b['count'], 0)
        events_b, status = self.service.pilot_list_export_request_events(
            self.principal_b)
        self.assertEqual(status, 200)
        self.assertEqual(events_b['count'], 0)
        own, status = self.service.pilot_get_export_request(
            self.principal_a, request_id)
        self.assertEqual(status, 200)
        self.assertEqual(own['status'], 'requested')
        self.assertEqual(own['tenant_id'], w['tenant_a'])

    def test_site_deletion_removes_own_readings_only_and_keeps_sessions(self):
        w = self.world
        # Cross-tenant deletion attempt is generic 404 and leaves B unchanged.
        status, denied, _ = self._request(
            'DELETE', f'/api/pilot/sites/{SITE_B}/readings',
            body={'confirm': SITE_B}, cookie=self.cookie_a)
        self.assertEqual(status, 404, denied)
        self.assertEqual(denied['error'],
                         'No ingested readings for this site')
        self._assert_absent(denied, self._markers_b())
        self.assertEqual(len(self.service.pilot_store.list_readings(
            w['tenant_b'])), 2)

        # Own-tenant shared-name site deletion removes only A's readings.
        status, deleted, _ = self._request(
            'DELETE', f'/api/pilot/sites/{SITE_SHARED}/readings',
            body={'confirm': SITE_SHARED}, cookie=self.cookie_a)
        self.assertEqual(status, 200, deleted)
        self.assertEqual(deleted['status'], 'deleted')
        self.assertEqual(deleted['deleted_count'], 1)
        a_sites = {item['site_id'] for item in self.service.pilot_store.list_readings(
            w['tenant_a'])}
        b_sites = {item['site_id'] for item in self.service.pilot_store.list_readings(
            w['tenant_b'])}
        self.assertEqual(a_sites, {SITE_A})
        self.assertEqual(b_sites, {SITE_SHARED, SITE_B})
        self.assertEqual([r['id'] for r in self.service.pilot_store.list_readings(
            w['tenant_b'], SITE_SHARED)], [w['reading_shared_b']])

        # Repeat deletion is generic 404, and B's same-named data exports intact.
        status, repeat, _ = self._request(
            'DELETE', f'/api/pilot/sites/{SITE_SHARED}/readings',
            body={'confirm': SITE_SHARED}, cookie=self.cookie_a)
        self.assertEqual(status, 404, repeat)
        self._assert_absent(repeat, self._markers_b())
        status, csv_b, _ = self._request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_b)
        self.assertEqual(status, 200)
        self.assertEqual(len(csv_b.strip().splitlines()), 3)
        self.assertIn(SITE_SHARED, csv_b)
        self.assertIn(SITE_B, csv_b)
        self._assert_absent(csv_b, self._markers_a())
        status, csv_a, _ = self._request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_a)
        self.assertEqual(status, 200)
        self.assertIn(SITE_A, csv_a)
        self.assertNotIn(SITE_SHARED, csv_a)

        # Site deletion is not account offboarding: A's session and login live.
        status, session_a, _ = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 200, session_a)
        self.assertEqual(session_a['principal']['tenant_id'], w['tenant_a'])
        status, login_a, headers = self._request(
            'POST', '/api/pilot/login',
            body={'email': EMAIL_A, 'password': PASSWORD_A}, cookie='')
        self.assertEqual(status, 200, login_a)
        self.assertIn('Set-Cookie', headers)
        self.assertEqual(login_a['principal']['tenant_id'], w['tenant_a'])

    def test_retention_execution_deletes_own_expired_data_only_and_keeps_auth(self):
        w = self.world
        future_now = datetime.now(timezone.utc) + timedelta(days=30)
        policy = pilot_retention.RetentionPolicy(
            readings_days=1, feedback_days=1, documents_days=1,
            policy_id='a476-synthetic-explicit-policy')
        b_before = {
            'readings': [row['id'] for row in self.service.pilot_store.list_readings(
                w['tenant_b'], limit=500)],
            'feedback': [row['id'] for row in
                         self.service.feedback_store.list_feedback(
                             w['tenant_b'], limit=500)],
            'docs': self.docs.count_uploads(w['tenant_b']),
        }
        plan = pilot_retention.build_retention_plan(
            self.principal_a, auth=self.service.auth, policy=policy,
            pilot_store=self.service.pilot_store,
            feedback_store=self.service.feedback_store,
            document_store=self.docs, now=future_now)
        self.assertEqual(plan['tenant_id'], w['tenant_a'])
        self.assertIs(plan['dry_run'], True)
        self.assertTrue(plan['actions'])
        self.assertTrue(all(action['tenant_id'] == w['tenant_a']
                            for action in plan['actions']))
        self._assert_absent(plan, self._markers_b())
        receipt = pilot_retention.execute_retention_plan(
            plan, self.principal_a, auth=self.service.auth,
            pilot_store=self.service.pilot_store,
            feedback_store=self.service.feedback_store,
            document_store=self.docs, now=future_now)
        self.assertEqual(receipt['tenant_id'], w['tenant_a'])
        self.assertIs(receipt['dry_run'], False)
        self.assertIs(receipt['executed'], True)
        self.assertEqual(receipt['status'], 'executed')
        self.assertEqual(receipt['deleted'], {
            'readings': 2, 'feedback': 1, 'documents': 1, 'total': 4})
        self.assertEqual(self.service.pilot_store.list_readings(
            w['tenant_a']), [])
        self.assertIsNone(self.service.feedback_store.get_feedback(
            w['tenant_a'], w['feedback_a']))
        self.assertEqual(self.docs.count_uploads(w['tenant_a']), 0)
        # Other tenant data is untouched.
        self.assertEqual(b_before['readings'], [
            row['id'] for row in self.service.pilot_store.list_readings(
                w['tenant_b'], limit=500)])
        self.assertEqual(b_before['feedback'], [
            row['id'] for row in self.service.feedback_store.list_feedback(
                w['tenant_b'], limit=500)])
        self.assertEqual(self.docs.count_uploads(w['tenant_b']),
                         b_before['docs'])
        self.assertEqual(len(self.service.pilot_store.list_readings(
            w['tenant_b'])), 2)
        # Auth/audit are protected: sessions, accounts and audit chains survive.
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])
        self.assertTrue(self.service.auth.verify_audit_chain()['ok'])
        self.assertEqual(self.service.tenant_audit.verify_chain()['ok'], True)
        status, session_a, _ = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 200, session_a)
        self.assertEqual(session_a['principal']['tenant_id'], w['tenant_a'])
        status, session_b, _ = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_b)
        self.assertEqual(status, 200, session_b)
        self.assertEqual(session_b['principal']['tenant_id'], w['tenant_b'])
        self.assertEqual(len(receipt['audit_events']), 1)
        event = receipt['audit_events'][0]
        self.assertIn('accounts_sessions', event['protected_categories'])
        event_text = json.dumps(event, sort_keys=True)
        self._assert_absent(event_text, self._markers_b())
        self.assertNotIn(PASSWORD_A, event_text)
        self.assertNotIn(PASSWORD_B, event_text)
        self.assertNotIn(self.token_a, event_text)
        self.assertNotIn(self.token_b, event_text)

    def test_deletion_request_is_dry_run_only_and_tenant_closure_surfaces_absent(self):
        w = self.world
        # Deletion-request service workflow is tenant-scoped planning only.
        record, status = self.service.pilot_submit_deletion_request(
            self.principal_a, categories=['readings'],
            reason='Synthetic A476 gate deletion request')
        self.assertEqual(status, 201, record)
        request_id = record['request_id']
        self.assertEqual(record['tenant_id'], w['tenant_a'])
        self.assertEqual(record['status'], 'pending')
        denied_b, status = self.service.pilot_get_deletion_request(
            self.principal_b, request_id)
        self.assertEqual(status, 404, denied_b)
        self.assertEqual(denied_b['error'], 'Deletion request not found')
        denied_b, status = self.service.pilot_approve_deletion_request(
            self.principal_b, request_id)
        self.assertEqual(status, 404, denied_b)
        self.assertEqual(denied_b['error'], 'Deletion request not found')
        listed_b, status = self.service.pilot_list_deletion_requests(
            self.principal_b)
        self.assertEqual(status, 200)
        self.assertEqual(listed_b['count'], 0)
        approved, status = self.service.pilot_approve_deletion_request(
            self.principal_a, request_id)
        self.assertEqual(status, 200, approved)
        self.assertEqual(approved['status'], 'approved')
        now = datetime.now(timezone.utc)
        scheduled, status = self.service.pilot_schedule_deletion_window(
            self.principal_a, request_id,
            window_start=(now - timedelta(minutes=1)).isoformat(),
            window_end=(now + timedelta(hours=1)).isoformat())
        self.assertEqual(status, 200, scheduled)
        eligibility, status = self.service.pilot_deletion_request_status(
            self.principal_a, request_id)
        self.assertEqual(status, 200, eligibility)
        self.assertEqual(eligibility['window_state'], 'open')
        self.assertIs(eligibility['eligible'], True)
        self.assertIs(eligibility['dry_run'], True)
        self.assertIs(eligibility['deletion_performed'], False)
        # The workflow never deletes data; both tenants' readings remain.
        self.assertEqual(len(self.service.pilot_store.list_readings(
            w['tenant_a'])), 2)
        self.assertEqual(len(self.service.pilot_store.list_readings(
            w['tenant_b'])), 2)

        # No tenant-wide closure/offboarding HTTP route exists (generic 404).
        candidate_routes = (
            ('DELETE', '/api/pilot/tenant', None),
            ('DELETE', f'/api/pilot/tenants/{w["tenant_b"]}', None),
            ('DELETE', f'/api/pilot/users/{EMAIL_A}', None),
            ('POST', '/api/pilot/tenant/delete',
             {'confirm': w['tenant_b']}),
            ('POST', '/api/pilot/offboarding', {'tenant_id': w['tenant_b']}),
            ('POST', '/api/pilot/users/disable', {'email': EMAIL_B}),
            ('POST', '/api/pilot/account/delete', {'confirm': True}),
        )
        for method, path, body in candidate_routes:
            with self.subTest(method=method, path=path):
                status, payload, _ = self._request(
                    method, path, body=body, cookie=self.cookie_a)
                self.assertEqual(status, 404, payload)
                self.assertEqual(payload['error'], 'Not found')
                self._assert_absent(payload, self._markers_b())
        self.assertEqual(len(self.service.pilot_store.list_readings(
            w['tenant_a'])), 2)
        self.assertEqual(len(self.service.pilot_store.list_readings(
            w['tenant_b'])), 2)
        # No tenant deletion/disable primitive exists on auth or service.
        for name in ('delete_tenant', 'disable_tenant', 'offboard_tenant',
                     'close_tenant', 'delete_account', 'erase_tenant'):
            self.assertFalse(hasattr(TenantAuthStore, name), name)
            self.assertFalse(hasattr(MiningService, name), name)
        # Operator CLI has no tenant/user/account deletion command.
        for command in ('delete-tenant', 'offboard-tenant', 'close-account',
                        'delete-account', 'purge-tenant'):
            with self.subTest(command=command):
                stderr = io.StringIO()
                with self.assertRaises(SystemExit) as caught, \
                        redirect_stderr(stderr):
                    pilot_admin.main(['--data-dir', self.tmp.name, command])
                self.assertEqual(caught.exception.code, 2)
                self.assertIn('invalid choice', stderr.getvalue())
                self.assertNotIn(PASSWORD_A, stderr.getvalue())
                self.assertNotIn(PASSWORD_B, stderr.getvalue())
        # Both tenant admins can still authenticate after the denied probes.
        status, session_b, _ = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_b)
        self.assertEqual(status, 200, session_b)
        self.assertEqual(session_b['principal']['tenant_id'], w['tenant_b'])

    def test_per_user_disable_revokes_only_that_user_but_is_not_tenant_deletion(self):
        w = self.world
        result = self.service.auth.disable_user(w['tenant_a'], EMAIL_A)
        self.assertEqual(result['status'], 'disabled')
        self.assertEqual(result['tenant_id'], w['tenant_a'])
        self.assertGreaterEqual(result['sessions_revoked'], 1)
        # Existing session no longer authenticates and provides no data.
        for path in ('/api/pilot/session', '/api/pilot/export.csv'):
            status, payload, _ = self._request(
                'GET', path, cookie=self.cookie_a)
            self.assertEqual(status, 401, payload)
            self.assertEqual(payload['error'], PROTECTED_MESSAGE)
            self._assert_absent(payload, self._markers_a())
            self._assert_absent(payload, self._markers_b())
        # Disabled credentials get generic 401 with no session/cookie.
        status, payload, headers = self._request(
            'POST', '/api/pilot/login',
            body={'email': EMAIL_A, 'password': PASSWORD_A}, cookie='')
        self.assertEqual(status, 401, payload)
        self.assertEqual(payload['error'], 'Invalid email or password')
        self.assertNotIn('Set-Cookie', headers)
        self.assertNotIn(EMAIL_A, json.dumps(payload))
        self.assertNotIn(PASSWORD_A, json.dumps(payload))
        # Other tenant is untouched and still exports its own data.
        status, session_b, _ = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_b)
        self.assertEqual(status, 200, session_b)
        self.assertEqual(session_b['principal']['tenant_id'], w['tenant_b'])
        status, csv_b, _ = self._request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_b)
        self.assertEqual(status, 200)
        self.assertIn(SITE_B, csv_b)
        self._assert_absent(csv_b, self._markers_a())
        # Data and account rows remain: disable is per-user suspension (and is
        # reversible via enable-user), not tenant deletion or data erasure.
        self.assertEqual(len(self.service.pilot_store.list_readings(
            w['tenant_a'])), 2)
        self.assertIsNotNone(self.service.feedback_store.get_feedback(
            w['tenant_a'], w['feedback_a']))
        self.assertEqual(self.docs.count_uploads(w['tenant_a']),
                         w['doc_count_a'])
        enabled = self.service.auth.enable_user(w['tenant_a'], EMAIL_A)
        self.assertEqual(enabled['status'], 'enabled')
        status, login_a, headers = self._request(
            'POST', '/api/pilot/login',
            body={'email': EMAIL_A, 'password': PASSWORD_A}, cookie='')
        self.assertEqual(status, 200, login_a)
        self.assertEqual(login_a['principal']['tenant_id'], w['tenant_a'])
        # Pre-disable cookie remains revoked even after re-enable.
        status, stale, _ = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 401, stale)


if __name__ == '__main__':
    unittest.main()

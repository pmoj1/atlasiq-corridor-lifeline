"""A336 focused synthetic tests: pilot API wiring for A326/A330/A331.

Loopback HTTP + disposable temp SQLite only; no real credentials, customer
data, network/provider calls or frontend changes. Proves:
- A331 audit-log integrity is wired into authenticated GET /api/pilot/audit via
  opt-in integrity=1/verify=true while the legacy default body is unchanged;
  tenant-scoped projection chains, stored-chain booleans, tamper detection,
  read-side-effect-free behavior, no secret values in integrity payload/logs.
- A330 export-request registry is instantiated in MiningService sharing existing
  pilot.sqlite3, authenticated own-tenant service methods enforce admin role
  for approve/ready and self-approval/state/expiry/tenant isolation, and the
  existing CSV export routes optionally enforce export_request_id ready gating
  while legacy requests without it remain byte-compatible.
- A326 deletion-request workflow is instantiated in MiningService sharing
  existing pilot.sqlite3 with authenticated own-tenant service methods and
  admin role checks for decisions/window/holds, dry-run only (no deletion),
  tenant isolation and audit mirror; legacy DELETE site-readings immediate
  contract is untouched and new HTTP workflow routes remain blocked by the
  route-inventory/OpenAPI scope (exact blocker recorded in DONE).
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from http.server import ThreadingHTTPServer

from corridor_lifeline import pilot_audit_integrity
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.tenant_auth import AuthError

TOKEN = 'a336-token-synthetic-do-not-leak-0001'
PASSWORD_A = 'synthetic-A336-password-alpha-9f3a'
PASSWORD_A2 = 'synthetic-A336-password-alpha2-7c1b'
PASSWORD_M = 'synthetic-A336-password-member-5d2e'
PASSWORD_B = 'synthetic-A336-password-beta-8e2b'
EMAIL_A = 'synthetic-a336-alpha@example.invalid'
EMAIL_A2 = 'synthetic-a336-alpha2@example.invalid'
EMAIL_M = 'synthetic-a336-member@example.invalid'
EMAIL_B = 'synthetic-a336-beta@example.invalid'
HEX32 = re.compile(r'^[0-9a-f]{32}$')
EXP_ID_RE = re.compile(r'^exp_[0-9a-f]{24}$')
DEL_ID_RE = re.compile(r'^del_[0-9a-f]{24}$')
SECRET_MARKER = 'SYNTHETIC_A336_SECRET_MARKER_DO_NOT_ECHO'
FIXED_MEASURED = '2024-01-01T06:00:00+00:00'


class PilotIntegrationA336Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.service.pilot_usage_limits = {
            'api_calls': None, 'documents': None, 'exports': None}
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant_a = self.service.auth.create_tenant('Synthetic A336 Alpha')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A336 Beta')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_A2, PASSWORD_A2, 'admin')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_M, PASSWORD_M, 'member')
        self.service.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        self.secret_markers = [
            TOKEN, PASSWORD_A, PASSWORD_A2, PASSWORD_M, PASSWORD_B,
            self.service.csrf, self.tmp.name, SECRET_MARKER,
        ]
        self.logins = {}
        # Seed one synthetic reading per tenant directly (no usage/auth side
        # effects) so legacy CSV exports have data to return.
        for tenant, site, actor in (
                (self.tenant_a, 'site-a', EMAIL_A),
                (self.tenant_b, 'site-b', EMAIL_B)):
            self.service.pilot_store.insert_readings(
                tenant,
                [{'site_id': site, 'measured_at': FIXED_MEASURED,
                  'tank_capacity_l': 500000, 'fuel_level_l': 185000,
                  'burn_lph': 4200, 'reserve_l': 50000}],
                actor=actor, source='manual')

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, method, path, *, body=None, cookie=None, headers=None,
                raw=None, content_type=None):
        request_headers = {
            'Host': self.base.split('//', 1)[1],
            'Origin': self.base,
            'X-AtlasIQ-Token': self.service.csrf,
        }
        if cookie:
            request_headers['Cookie'] = cookie
        data = raw
        if raw is not None:
            request_headers['Content-Type'] = content_type or 'application/json'
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            request_headers['Content-Type'] = 'application/json'
        elif method in ('POST', 'DELETE'):
            data = b''
        request_headers.update(headers or {})
        request = Request(self.base + path, data=data,
                          headers=request_headers, method=method)
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        raw_response = response.read()
        response_type = response.headers.get('Content-Type') or ''
        if 'json' in response_type and raw_response:
            payload = json.loads(raw_response.decode('utf-8'))
        else:
            payload = raw_response
        return response.status, payload, response.headers, raw_response

    def login(self, email, password):
        key = (email, password)
        if key in self.logins:
            return self.logins[key]
        status, payload, headers, raw = self.request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password}, cookie='')
        self.assertEqual(status, 200, payload)
        cookie = headers['Set-Cookie'].split(';', 1)[0]
        token = cookie.split('=', 1)[1]
        self.secret_markers.extend([cookie, token])
        principal = payload['principal']
        self.logins[key] = (principal, cookie)
        return principal, cookie

    def assert_no_secret_text(self, value, *, extras=()):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        for secret in self.secret_markers + list(extras):
            if secret:
                self.assertNotIn(str(secret), text)
        for marker in ('Traceback', 'File "', 'OperationalError'):
            self.assertNotIn(marker, text)

    def assert_error_response(self, status, payload, headers, raw,
                              expected_status, expected_error=None):
        self.assertEqual(status, expected_status, payload)
        self.assertIsInstance(payload, dict)
        self.assertEqual(set(payload), {'error', 'request_id'})
        if expected_error is not None:
            self.assertEqual(payload['error'], expected_error)
        self.assertRegex(payload['request_id'], HEX32)
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        self.assertNotIn('Set-Cookie', headers)
        self.assert_no_secret_text(raw.decode('utf-8'))


class AuditIntegrityWiringTests(PilotIntegrationA336Case):
    def test_audit_integrity_opt_in_legacy_default_tamper_and_isolation(self):
        principal_a, cookie_a = self.login(EMAIL_A, PASSWORD_A)
        principal_b, cookie_b = self.login(EMAIL_B, PASSWORD_B)
        self.assertEqual(principal_a['role'], 'admin')
        self.assertEqual(principal_b['role'], 'admin')
        # Give tenant A extra own-tenant audit rows so tenant-isolated counts
        # differ from tenant B's seeded reading row.
        for index in range(2):
            self.service.pilot_store.add_audit(
                self.tenant_a, EMAIL_A, 'synthetic_a336_note',
                detail={'note': 'safe synthetic note', 'index': index})
        # Legacy default response is exactly unchanged (items + auth_entries).
        status, legacy_a, headers_a, raw_a = self.request(
            'GET', '/api/pilot/audit', cookie=cookie_a)
        self.assertEqual(status, 200, legacy_a)
        self.assertEqual(set(legacy_a), {'items', 'auth_entries'})
        self.assertNotIn('Set-Cookie', headers_a)
        self.assert_no_secret_text(raw_a.decode('utf-8'))
        self.assertTrue({item['tenant_id'] for item in legacy_a['items']}
                        <= {self.tenant_a})

        # Opt-in integrity call is read-only: SQLite file bytes unchanged.
        data_dir = Path(self.tmp.name)
        pilot_path = data_dir / 'pilot.sqlite3'
        auth_path = data_dir / 'auth.sqlite3'
        for store in (self.service.pilot_store, self.service.tenant_audit,
                      self.service.auth, self.service.deletion_requests,
                      self.service.export_requests):
            if getattr(store, '_db', None) is not None:
                store._db.commit()
        pilot_before = pilot_path.read_bytes()
        auth_before = auth_path.read_bytes()
        status, audit_a, headers, raw = self.request(
            'GET', '/api/pilot/audit?integrity=1', cookie=cookie_a)
        self.assertEqual(status, 200, audit_a)
        self.assertEqual(pilot_path.read_bytes(), pilot_before)
        self.assertEqual(auth_path.read_bytes(), auth_before)
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(set(audit_a), {
            'items', 'auth_entries', 'integrity', 'integrity_sources',
            'stored_chain_ok', 'stored_chains'})
        self.assertEqual(audit_a['items'], legacy_a['items'])
        self.assertEqual(audit_a['auth_entries'], legacy_a['auth_entries'])
        self.assertEqual(set(audit_a['integrity']), {
            'ok', 'checked', 'broken_at', 'reason'})
        self.assertEqual(audit_a['integrity']['ok'], True)
        self.assertIsNone(audit_a['integrity']['broken_at'])
        self.assertIsNone(audit_a['integrity']['reason'])
        self.assertIsInstance(audit_a['integrity']['checked'], int)
        self.assertGreater(audit_a['integrity']['checked'], 0)
        self.assertEqual(set(audit_a['integrity_sources']),
                         {'pilot_audit', 'tenant_audit', 'auth_audit'})
        for verdict in audit_a['integrity_sources'].values():
            self.assertEqual(set(verdict),
                             {'ok', 'checked', 'broken_at', 'reason'})
            self.assertIs(verdict['ok'], True)
            self.assertIsNone(verdict['broken_at'])
            self.assertIsNone(verdict['reason'])
        self.assertIs(audit_a['stored_chain_ok'], True)
        self.assertEqual(audit_a['stored_chains'], {
            'pilot_audit': True, 'tenant_audit': True, 'auth_audit': True})
        # Tenant A has seeded pilot_audit rows; B has none.
        self.assertEqual(
            audit_a['integrity_sources']['pilot_audit']['checked'],
            len(self.service.pilot_store.list_audit(self.tenant_a, 500, 0)))
        self.assertGreater(
            audit_a['integrity_sources']['pilot_audit']['checked'], 0)

        # verify=true alias returns the same safe integrity payload.
        status, audit_alias, _headers, raw_alias = self.request(
            'GET', '/api/pilot/audit?verify=true', cookie=cookie_a)
        self.assertEqual(status, 200, audit_alias)
        for key in ('integrity', 'integrity_sources', 'stored_chain_ok',
                    'stored_chains'):
            self.assertEqual(audit_alias[key], audit_a[key])
        self.assertEqual(audit_alias['items'], legacy_a['items'])
        self.assert_no_secret_text(raw.decode('utf-8'))
        self.assert_no_secret_text(raw_alias.decode('utf-8'))

        # Integrity-only payload contains no audit values/actors/details or
        # tenant ids/cookies/secrets.
        integrity_only = {
            key: audit_a[key] for key in (
                'integrity', 'integrity_sources', 'stored_chain_ok',
                'stored_chains')}
        integrity_text = json.dumps(integrity_only, sort_keys=True)
        for forbidden in (EMAIL_A, EMAIL_B, self.tenant_a, self.tenant_b,
                          'reading_manual'):
            self.assertNotIn(forbidden, integrity_text)
        self.assert_no_secret_text(integrity_text)

        # Tenant B sees only its own seeded reading audit row (1) and no A
        # rows/details; tenant-isolated checked counts differ (A has 3).
        self.assertEqual(
            audit_a['integrity_sources']['pilot_audit']['checked'], 3)
        status, audit_b, _headers, raw_b = self.request(
            'GET', '/api/pilot/audit?integrity=1', cookie=cookie_b)
        self.assertEqual(status, 200, audit_b)
        self.assertEqual(audit_b['integrity']['ok'], True)
        self.assertEqual(
            audit_b['integrity_sources']['pilot_audit']['checked'], 1)
        self.assertEqual(len(audit_b['items']), 1)
        self.assertEqual({item['tenant_id'] for item in audit_b['items']},
                         {self.tenant_b})
        self.assertNotIn(self.tenant_a, json.dumps(audit_b['items']))
        self.assertNotIn('synthetic_a336_note',
                         json.dumps(audit_b['items']))
        self.assert_no_secret_text(raw_b.decode('utf-8'))

        # Invalid flag values are generic 422 without echo; auth still first.
        output = io.StringIO()
        with redirect_stderr(output):
            for query in ('integrity=0', 'integrity=1&integrity=1',
                          'verify=no', 'integrity=1&verify=1'):
                status, payload, headers, raw = self.request(
                    'GET', f'/api/pilot/audit?{query}', cookie=cookie_a)
                self.assert_error_response(
                    status, payload, headers, raw, 422,
                    'Invalid integrity flag; use integrity=1')
        self.assert_no_secret_text(output.getvalue())
        output = io.StringIO()
        with redirect_stderr(output):
            status, payload, _headers, raw = self.request(
                'GET', '/api/pilot/audit?integrity=1', cookie='')
        self.assertEqual(status, 401)
        self.assertEqual(payload['error'],
                         'Sign in with a pilot account to continue.')
        self.assertNotIn('integrity', payload)
        self.assert_no_secret_text(raw.decode('utf-8'))
        self.assert_no_secret_text(output.getvalue())

        # Stored-chain tamper is detected without exposing raw tampered values,
        # global row ids/counts, actors, details or secrets.
        with sqlite3.connect(pilot_path) as db:
            row = db.execute(
                'SELECT id FROM pilot_audit WHERE tenant_id=? ORDER BY id LIMIT 1',
                (self.tenant_a,)).fetchone()
            self.assertIsNotNone(row)
            trigger_sql = db.execute(
                "SELECT sql FROM sqlite_master WHERE type='trigger' "
                "AND name='trg_pilot_audit_no_update'").fetchone()[0]
            # Simulate a stronger raw writer: drop the A581 trigger, tamper,
            # then restore the trigger; the hash chain must still detect it.
            db.execute('DROP TRIGGER trg_pilot_audit_no_update')
            db.execute(
                'UPDATE pilot_audit SET detail=? WHERE id=?',
                (json.dumps({'tampered': 'SYNTHETIC_A336_TAMPER_MARKER'}),
                 row[0]))
            db.execute(trigger_sql)
            db.commit()
        output = io.StringIO()
        with redirect_stderr(output):
            status, audit_tampered, _headers, raw_tampered = self.request(
                'GET', '/api/pilot/audit?integrity=1', cookie=cookie_a)
        self.assertEqual(status, 200, audit_tampered)
        self.assertIs(audit_tampered['integrity']['ok'], False)
        self.assertIs(audit_tampered['stored_chain_ok'], False)
        self.assertIs(audit_tampered['stored_chains']['pilot_audit'], False)
        self.assertIn(audit_tampered['integrity']['reason'],
                      pilot_audit_integrity.FAILURE_REASONS)
        self.assertIsNone(audit_tampered['integrity']['broken_at'])
        tampered_integrity = json.dumps({
            key: audit_tampered[key] for key in (
                'integrity', 'integrity_sources', 'stored_chain_ok',
                'stored_chains')}, sort_keys=True)
        self.assertNotIn('SYNTHETIC_A336_TAMPER_MARKER', tampered_integrity)
        self.assert_no_secret_text(tampered_integrity)
        self.assert_no_secret_text(output.getvalue())


class ExportRequestWiringTests(PilotIntegrationA336Case):
    def test_export_request_lifecycle_gate_roles_and_legacy_contract(self):
        principal_admin, cookie_a = self.login(EMAIL_A, PASSWORD_A)
        principal_admin2, cookie_a2 = self.login(EMAIL_A2, PASSWORD_A2)
        principal_member, cookie_m = self.login(EMAIL_M, PASSWORD_M)
        principal_b, cookie_b = self.login(EMAIL_B, PASSWORD_B)
        self.assertEqual(
            (principal_admin['role'], principal_admin2['role'],
             principal_member['role'], principal_b['role']),
            ('admin', 'admin', 'member', 'admin'))

        # Legacy CSV export and site CSV export work without any export request
        # and create no registry rows (exact legacy headers/body contract).
        status, legacy_csv, headers, raw_legacy = self.request(
            'GET', '/api/pilot/export.csv', cookie=cookie_a)
        self.assertEqual(status, 200, legacy_csv)
        self.assertIn('text/csv', headers.get('Content-Type', ''))
        self.assertEqual(
            headers.get('Content-Disposition'),
            'attachment; filename="atlasiq-all-sites-readings.csv"')
        self.assertNotIn('Set-Cookie', headers)
        self.assertIn(b'site-a', legacy_csv)
        self.assert_no_secret_text(legacy_csv.decode('utf-8'))
        status, legacy_site_csv, site_headers, _raw = self.request(
            'GET', '/api/pilot/sites/site-a/export.csv', cookie=cookie_a)
        self.assertEqual(status, 200, legacy_site_csv)
        self.assertEqual(
            site_headers.get('Content-Disposition'),
            'attachment; filename="atlasiq-site-a-readings.csv"')
        self.assertEqual(
            self.service.export_requests.list_requests(
                self.tenant_a)['count'], 0)

        # Authenticated member may request; approve/mark_ready require admin.
        req_member, status_code = self.service.pilot_request_export(
            principal_member, datasets=['readings'], duration_seconds=60)
        # Service returns (record, 201) per wiring helper.
        self.assertIsInstance(status_code, int)
        self.assertEqual(status_code, 201, req_member)
        self.assertRegex(req_member['request_id'], EXP_ID_RE)
        self.assertEqual(
            (req_member['tenant_id'], req_member['status'],
             req_member['requested_by'], req_member['datasets']),
            (self.tenant_a, 'requested', EMAIL_M, ['readings']))
        self.assert_no_secret_text(req_member)
        member_req_id = req_member['request_id']
        with self.assertRaises(AuthError):
            self.service.pilot_approve_export_request(
                principal_member, member_req_id)
        with self.assertRaises(AuthError):
            self.service.pilot_mark_export_request_ready(
                principal_member, member_req_id)
        self.assertEqual(
            self.service.pilot_get_export_request(
                principal_member, member_req_id)[0]['status'], 'requested')

        # Self-approval refused even for an admin; second admin approves.
        req_admin, code = self.service.pilot_request_export(
            principal_admin, datasets=['readings'], duration_seconds=60)
        self.assertEqual(code, 201)
        admin_req_id = req_admin['request_id']
        payload, code = self.service.pilot_approve_export_request(
            principal_admin, admin_req_id)
        self.assertEqual(code, 409)
        self.assertEqual(
            payload['error'],
            'Export request must be approved by a different actor')
        self.assertEqual(
            self.service.pilot_get_export_request(
                principal_admin, admin_req_id)[0]['status'], 'requested')
        approved, code = self.service.pilot_approve_export_request(
            principal_admin2, member_req_id)
        self.assertEqual(code, 200)
        self.assertEqual(
            (approved['status'], approved['approved_by']),
            ('approved', EMAIL_A2))
        self.assertIsNotNone(approved['expires_at'])
        self.assert_no_secret_text(approved)

        # Approved-but-not-ready request cannot be used by the export route.
        output = io.StringIO()
        with redirect_stderr(output):
            status, payload, headers, raw = self.request(
                'GET', f'/api/pilot/export.csv?export_request_id={member_req_id}',
                cookie=cookie_a)
            self.assert_error_response(
                status, payload, headers, raw, 409,
                'Export request is not ready')
        self.assert_no_secret_text(output.getvalue())

        # Mark ready (admin only) yields metadata-only deterministic plan.
        ready, code = self.service.pilot_mark_export_request_ready(
            principal_admin2, member_req_id)
        self.assertEqual(code, 200)
        self.assertEqual(ready['status'], 'ready')
        self.assertEqual(ready['ready_by'], EMAIL_A2)
        self.assertRegex(ready['manifest_plan_sha256'], r'^[0-9a-f]{64}$')
        self.assertIs(ready['manifest_plan']['actual_export_performed'], False)
        self.assertIs(ready['manifest_plan']['files_generated'], False)
        self.assertEqual(
            ready['manifest_plan']['checksum_scope'],
            'planning_metadata_only')
        self.assertIsNone(ready['manifest_plan']['content_checksums'])
        self.assertTrue(all(
            entry['content_included'] is False
            for entry in ready['manifest_plan']['planned_entries']))
        self.assert_no_secret_text(ready)

        # Ready request gates all-sites and site CSV routes; CSV remains
        # byte-compatible and audit rows link the request id.
        status, gated_csv, headers, raw_gated = self.request(
            'GET', f'/api/pilot/export.csv?export_request_id={member_req_id}',
            cookie=cookie_a)
        self.assertEqual(status, 200, gated_csv)
        self.assertEqual(gated_csv, legacy_csv)
        self.assertEqual(
            headers.get('Content-Disposition'),
            'attachment; filename="atlasiq-all-sites-readings.csv"')
        self.assertNotIn('Set-Cookie', headers)
        status, gated_site_csv, _headers, _raw = self.request(
            'GET',
            f'/api/pilot/sites/site-a/export.csv?export_request_id={member_req_id}',
            cookie=cookie_a)
        self.assertEqual(status, 200, gated_site_csv)
        self.assertEqual(gated_site_csv, legacy_site_csv)
        audit_items = self.service.pilot_store.list_audit(
            self.tenant_a, 10, 0)
        linked = [item for item in audit_items
                  if item.get('detail', {}).get('export_request_id')
                  == member_req_id]
        self.assertGreaterEqual(len(linked), 2)
        self.assertEqual(
            {item['action'] for item in linked[:2]},
            {'data_export', 'data_export_all'})

        # Pending/cancelled/feedback-only/expired request gating errors.
        req_pending, code = self.service.pilot_request_export(
            principal_member, datasets=['readings'], duration_seconds=60)
        self.assertEqual(code, 201)
        pending_id = req_pending['request_id']
        output = io.StringIO()
        with redirect_stderr(output):
            status, payload, headers, raw = self.request(
                'GET', f'/api/pilot/export.csv?export_request_id={pending_id}',
                cookie=cookie_a)
            self.assert_error_response(
                status, payload, headers, raw, 409,
                'Export request is not ready')
            cancelled, code = self.service.pilot_cancel_export_request(
                principal_admin, pending_id)
            self.assertEqual(code, 200)
            self.assertEqual(cancelled['status'], 'cancelled')
            events_before = self.service.pilot_list_export_request_events(
                principal_admin)[0]['count']
            replay, code = self.service.pilot_cancel_export_request(
                principal_member, pending_id)
            self.assertEqual(code, 200)
            self.assertEqual(replay['status'], 'cancelled')
            self.assertEqual(
                self.service.pilot_list_export_request_events(
                    principal_member)[0]['count'], events_before)
            status, payload, headers, raw = self.request(
                'GET', f'/api/pilot/export.csv?export_request_id={pending_id}',
                cookie=cookie_a)
            self.assert_error_response(
                status, payload, headers, raw, 409,
                'Export request is not ready')

            req_feedback, code = self.service.pilot_request_export(
                principal_member, datasets=['feedback'], duration_seconds=60)
            self.assertEqual(code, 201)
            feedback_id = req_feedback['request_id']
            self.service.pilot_approve_export_request(
                principal_admin2, feedback_id)
            self.service.pilot_mark_export_request_ready(
                principal_admin2, feedback_id)
            status, payload, headers, raw = self.request(
                'GET', f'/api/pilot/export.csv?export_request_id={feedback_id}',
                cookie=cookie_a)
            self.assert_error_response(
                status, payload, headers, raw, 409,
                'Export request does not cover readings')

            req_exp, code = self.service.pilot_request_export(
                principal_member, datasets=['readings'], duration_seconds=60)
            self.assertEqual(code, 201)
            exp_id = req_exp['request_id']
            self.service.pilot_approve_export_request(
                principal_admin2, exp_id)
            ready_exp, code = self.service.pilot_mark_export_request_ready(
                principal_admin2, exp_id)
            self.assertEqual(code, 200)
            saved_now = self.service.export_requests._now
            try:
                self.service.export_requests._now = (
                    lambda expiry=ready_exp['expires_at']: expiry + 1)
                status, payload, headers, raw = self.request(
                    'GET', f'/api/pilot/export.csv?export_request_id={exp_id}',
                    cookie=cookie_a)
                self.assert_error_response(
                    status, payload, headers, raw, 409,
                    'Export request has expired')
                expired_payload, code = (
                    self.service.pilot_cancel_export_request(
                        principal_member, exp_id))
                self.assertEqual(code, 409)
                self.assertEqual(expired_payload['error'],
                                 'Export request has expired')
            finally:
                self.service.export_requests._now = saved_now

            # Invalid/duplicate/blank/long request ids are generic 422.
            for query in (
                    'export_request_id=bad',
                    f'export_request_id={member_req_id}&export_request_id={member_req_id}',
                    'export_request_id=',
                    'export_request_id=' + 'x' * 81):
                for path in ('/api/pilot/export.csv',
                             '/api/pilot/sites/site-a/export.csv'):
                    status, payload, headers, raw = self.request(
                        'GET', f'{path}?{query}', cookie=cookie_a)
                    self.assert_error_response(
                        status, payload, headers, raw, 422,
                        'Invalid export request id')
        self.assert_no_secret_text(output.getvalue())

        # Tenant isolation: B cannot see/use/operate on A's request ids and
        # its lists/events are own-tenant only; legacy B export still works.
        output = io.StringIO()
        with redirect_stderr(output):
            for request_id in (member_req_id, pending_id):
                status, payload, headers, raw = self.request(
                    'GET', f'/api/pilot/export.csv?export_request_id={request_id}',
                    cookie=cookie_b)
                self.assert_error_response(
                    status, payload, headers, raw, 404,
                    'Export request not found')
                payload, code = self.service.pilot_get_export_request(
                    principal_b, request_id)
                self.assertEqual((code, payload['error']),
                                 (404, 'Export request not found'))
                payload, code = self.service.pilot_cancel_export_request(
                    principal_b, request_id)
                self.assertEqual((code, payload['error']),
                                 (404, 'Export request not found'))
                payload, code = self.service.pilot_approve_export_request(
                    principal_b, request_id)
                self.assertEqual((code, payload['error']),
                                 (404, 'Export request not found'))
        self.assert_no_secret_text(output.getvalue())
        b_requests, code = self.service.pilot_list_export_requests(principal_b)
        self.assertEqual((code, b_requests), (200, {'items': [], 'count': 0}))
        b_events, code = self.service.pilot_list_export_request_events(
            principal_b)
        self.assertEqual((code, b_events), (200, {'items': [], 'count': 0}))
        a_requests, code = self.service.pilot_list_export_requests(
            principal_admin, status='ready')
        self.assertEqual(code, 200)
        self.assertTrue(a_requests['items'])
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in a_requests['items']))
        self.assertIn(member_req_id,
                      {item['request_id'] for item in a_requests['items']})
        self.assert_no_secret_text(a_requests)
        a_events, code = self.service.pilot_list_export_request_events(
            principal_admin)
        self.assertEqual(code, 200)
        self.assertTrue(a_events['items'])
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in a_events['items']))
        self.assert_no_secret_text(a_events)
        status, b_legacy, _headers, raw_b = self.request(
            'GET', '/api/pilot/export.csv', cookie=cookie_b)
        self.assertEqual(status, 200, b_legacy)
        self.assertIn(b'site-b', b_legacy)
        self.assertNotIn(b'site-a', b_legacy)
        # Legacy no-request export still works for A and is unchanged.
        status, legacy_after, _headers, _raw = self.request(
            'GET', '/api/pilot/export.csv', cookie=cookie_a)
        self.assertEqual(status, 200, legacy_after)
        self.assertEqual(legacy_after, legacy_csv)


class DeletionRequestWiringTests(PilotIntegrationA336Case):
    def test_deletion_request_service_roles_tenant_isolation_and_legacy_delete(self):
        principal_admin, cookie_a = self.login(EMAIL_A, PASSWORD_A)
        principal_member, cookie_m = self.login(EMAIL_M, PASSWORD_M)
        principal_b, cookie_b = self.login(EMAIL_B, PASSWORD_B)
        self.assertEqual(
            (principal_admin['role'], principal_member['role'],
             principal_b['role']), ('admin', 'member', 'admin'))

        # Both A326/A330 tables share existing private pilot.sqlite3; no new
        # database file was added.
        data_dir = Path(self.tmp.name)
        self.assertFalse((data_dir / 'deletion_requests.sqlite3').exists())
        self.assertFalse((data_dir / 'export_requests.sqlite3').exists())
        with sqlite3.connect(data_dir / 'pilot.sqlite3') as db:
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({
            'pilot_deletion_requests', 'pilot_deletion_request_events',
            'pilot_export_requests', 'pilot_export_request_events',
            'pilot_readings', 'pilot_audit'} <= tables)
        self.assertFalse((data_dir / 'pilot.sqlite3').stat().st_mode & 0o077)

        # Member can submit a pending request; nothing is deleted.
        request_id = 'del_a336_alpha'
        record, code = self.service.pilot_submit_deletion_request(
            principal_member, categories=['readings'],
            reason='synthetic retention cleanup', request_id=request_id)
        self.assertEqual(code, 201, record)
        self.assertEqual(
            (record['tenant_id'], record['request_id'], record['status'],
             record['categories'], record['requested_by'],
             record['legal_hold']),
            (self.tenant_a, request_id, 'pending', ['readings'],
             EMAIL_M, False))
        self.assertEqual(
            [event['event_type'] for event in record['audit_events']],
            ['submitted'])
        self.assert_no_secret_text(record)
        mirror = self.service.tenant_audit.query(
            self.tenant_a, action='deletion_request_submitted')
        self.assertEqual(len(mirror), 1)
        self.assertEqual((mirror[0]['entity_id'], mirror[0]['actor']),
                         (request_id, EMAIL_M))
        self.assert_no_secret_text(mirror)

        # Non-admin cannot approve/deny/schedule/hold/release; state unchanged.
        for action in (
                lambda: self.service.pilot_approve_deletion_request(
                    principal_member, request_id),
                lambda: self.service.pilot_deny_deletion_request(
                    principal_member, request_id, reason='synthetic deny'),
                lambda: self.service.pilot_schedule_deletion_window(
                    principal_member, request_id,
                    window_start='2026-01-01T00:00:00+00:00',
                    window_end='2026-01-01T01:00:00+00:00'),
                lambda: self.service.pilot_place_deletion_legal_hold(
                    principal_member, request_id, reason='synthetic hold'),
                lambda: self.service.pilot_release_deletion_legal_hold(
                    principal_member, request_id, reason='synthetic release')):
            with self.assertRaises(AuthError):
                action()
        self.assertEqual(
            self.service.pilot_get_deletion_request(
                principal_admin, request_id)[0]['status'], 'pending')
        events_payload, code = self.service.pilot_list_deletion_events(
            principal_admin, request_id=request_id)
        self.assertEqual((code, events_payload['count']), (200, 1))

        # Admin approves; duplicate transition conflicts safely; no execution.
        approved, code = self.service.pilot_approve_deletion_request(
            principal_admin, request_id)
        self.assertEqual(code, 200, approved)
        self.assertEqual(
            (approved['status'], approved['approved_by']),
            ('approved', EMAIL_A))
        self.assertEqual(
            [event['event_type'] for event in approved['audit_events']],
            ['submitted', 'approved'])
        self.assert_no_secret_text(approved)
        conflict, code = self.service.pilot_approve_deletion_request(
            principal_admin, request_id)
        self.assertEqual(code, 409, conflict)
        self.assertEqual(conflict['error'], 'Deletion request is not pending')
        status_payload, code = self.service.pilot_deletion_request_status(
            principal_admin, request_id)
        self.assertEqual(code, 200, status_payload)
        self.assertEqual(
            (status_payload['status'], status_payload['window_state'],
             status_payload['eligible'], status_payload['reason'],
             status_payload['dry_run'], status_payload['deletion_performed'],
             status_payload['external_calls']),
            ('approved', 'unscheduled', False,
             'execution_window_not_scheduled', True, False, 0))
        self.assertGreater(
            len(self.service.pilot_store.export_readings(self.tenant_a)), 0)

        # Schedule future window, then evaluate inside it via injected clock.
        now = datetime.now(timezone.utc)
        start = (now + timedelta(hours=1)).replace(microsecond=0)
        end = (now + timedelta(hours=2)).replace(microsecond=0)
        scheduled, code = self.service.pilot_schedule_deletion_window(
            principal_admin, request_id,
            window_start=start.isoformat(), window_end=end.isoformat())
        self.assertEqual(code, 200, scheduled)
        self.assertEqual(scheduled['window_scheduled_by'], EMAIL_A)
        self.assertEqual(
            [event['event_type'] for event in scheduled['audit_events']],
            ['submitted', 'approved', 'execution_window_scheduled'])
        status_payload, code = self.service.pilot_deletion_request_status(
            principal_admin, request_id)
        self.assertEqual(
            (status_payload['window_state'], status_payload['eligible'],
             status_payload['reason']),
            ('before_window', False, 'before_execution_window'))
        saved_now = self.service.deletion_requests._now
        try:
            between = (start + timedelta(minutes=30)).timestamp()
            self.service.deletion_requests._now = lambda: between
            status_payload, code = self.service.pilot_deletion_request_status(
                principal_member, request_id)
            self.assertEqual(code, 200, status_payload)
            self.assertEqual(
                (status_payload['window_state'], status_payload['eligible'],
                 status_payload['reason'], status_payload['dry_run'],
                 status_payload['deletion_performed'],
                 status_payload['external_calls']),
                ('open', True, None, True, False, 0))
            self.assert_no_secret_text(status_payload)

            # Legal hold blocks eligibility; release restores it; duplicate
            # hold / release-without-hold are clear conflicts.
            held, code = self.service.pilot_place_deletion_legal_hold(
                principal_admin, request_id, reason='synthetic legal hold')
            self.assertEqual(code, 200, held)
            self.assertIs(held['legal_hold'], True)
            self.assertEqual(held['legal_hold_placed_by'], EMAIL_A)
            held_status, code = self.service.pilot_deletion_request_status(
                principal_admin, request_id)
            self.assertEqual(
                (held_status['eligible'], held_status['reason'],
                 held_status['legal_hold']), (False, 'legal_hold', True))
            duplicate, code = self.service.pilot_place_deletion_legal_hold(
                principal_admin, request_id, reason='second hold')
            self.assertEqual(code, 409, duplicate)
            released, code = self.service.pilot_release_deletion_legal_hold(
                principal_admin, request_id, reason='synthetic hold released')
            self.assertEqual(code, 200, released)
            self.assertIs(released['legal_hold'], False)
            released_status, code = self.service.pilot_deletion_request_status(
                principal_admin, request_id)
            self.assertEqual(
                (released_status['eligible'], released_status['window_state']),
                (True, 'open'))
            again, code = self.service.pilot_release_deletion_legal_hold(
                principal_admin, request_id, reason='no hold')
            self.assertEqual(code, 409, again)
            self.assertEqual(again['error'], 'No active legal hold')
        finally:
            self.service.deletion_requests._now = saved_now
        # No actual deletion was performed by any request/hold operation.
        remaining = self.service.pilot_store.export_readings(
            self.tenant_a, 'site-a')
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]['site_id'], 'site-a')

        # Deny flow + denied transitions/status.
        denied_id = 'del_a336_beta'
        pending2, code = self.service.pilot_submit_deletion_request(
            principal_member, categories=['feedback'],
            reason='synthetic second request', request_id=denied_id)
        self.assertEqual(code, 201, pending2)
        denied, code = self.service.pilot_deny_deletion_request(
            principal_admin, denied_id, reason='synthetic denial reason')
        self.assertEqual(code, 200, denied)
        self.assertEqual(
            (denied['status'], denied['denied_by'], denied['denial_reason']),
            ('denied', EMAIL_A, 'synthetic denial reason'))
        denied_status, code = self.service.pilot_deletion_request_status(
            principal_admin, denied_id)
        self.assertEqual(
            (denied_status['eligible'], denied_status['reason']),
            (False, 'request_denied'))
        conflict, code = self.service.pilot_approve_deletion_request(
            principal_admin, denied_id)
        self.assertEqual(code, 409, conflict)
        conflict, code = self.service.pilot_place_deletion_legal_hold(
            principal_admin, denied_id, reason='hold denied')
        self.assertEqual(code, 409, conflict)
        self.assertEqual(
            conflict['error'],
            'Cannot place a legal hold on a denied request')

        # Secret-like/invalid input is rejected fixed with no echo/no mutation.
        output = io.StringIO()
        with redirect_stderr(output):
            payload, code = self.service.pilot_submit_deletion_request(
                principal_member, categories=['readings'],
                reason='password=' + SECRET_MARKER,
                request_id='del_a336_reject')
            self.assertEqual(code, 422)
            self.assertNotIn(SECRET_MARKER, json.dumps(payload))
            payload, code = self.service.pilot_submit_deletion_request(
                principal_member, categories=['accounts_sessions'],
                reason='synthetic', request_id='del_a336_reject2')
            self.assertEqual(code, 422)
            self.assertNotIn('accounts_sessions', payload['error'])
            payload, code = self.service.pilot_schedule_deletion_window(
                principal_admin, request_id,
                window_start='not-a-date-' + SECRET_MARKER,
                window_end='also-bad')
            self.assertEqual(code, 422)
            self.assertNotIn(SECRET_MARKER, json.dumps(payload))
        self.assert_no_secret_text(output.getvalue())
        rejected_get, code = self.service.pilot_get_deletion_request(
            principal_admin, 'del_a336_reject')
        self.assertEqual((code, rejected_get['error']),
                         (404, 'Deletion request not found'))

        # Strict tenant isolation: B gets generic not-found/empty lists/events
        # and cannot mutate A's request; list/get own-tenant filtered.
        payload, code = self.service.pilot_get_deletion_request(
            principal_b, request_id)
        self.assertEqual((code, payload['error']),
                         (404, 'Deletion request not found'))
        payload, code = self.service.pilot_deletion_request_status(
            principal_b, request_id)
        self.assertEqual((code, payload['error']),
                         (404, 'Deletion request not found'))
        for call in (
                lambda: self.service.pilot_approve_deletion_request(
                    principal_b, request_id),
                lambda: self.service.pilot_deny_deletion_request(
                    principal_b, request_id, reason='synthetic foreign'),
                lambda: self.service.pilot_schedule_deletion_window(
                    principal_b, request_id,
                    window_start=start.isoformat(),
                    window_end=end.isoformat()),
                lambda: self.service.pilot_place_deletion_legal_hold(
                    principal_b, request_id, reason='synthetic foreign'),
                lambda: self.service.pilot_release_deletion_legal_hold(
                    principal_b, request_id, reason='synthetic foreign')):
            payload, code = call()
            self.assertEqual((code, payload['error']),
                             (404, 'Deletion request not found'))
        b_list, code = self.service.pilot_list_deletion_requests(principal_b)
        self.assertEqual((code, b_list), (200, {'items': [], 'count': 0}))
        b_events, code = self.service.pilot_list_deletion_events(principal_b)
        self.assertEqual((code, b_events), (200, {'items': [], 'count': 0}))
        a_list, code = self.service.pilot_list_deletion_requests(
            principal_admin)
        self.assertEqual(code, 200)
        self.assertEqual(a_list['count'], 2)
        self.assertEqual({item['request_id'] for item in a_list['items']},
                         {request_id, denied_id})
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in a_list['items']))
        self.assert_no_secret_text(a_list)
        a_events, code = self.service.pilot_list_deletion_events(
            principal_admin)
        self.assertEqual(code, 200)
        self.assertTrue(a_events['items'])
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in a_events['items']))
        self.assert_no_secret_text(a_events)
        # Same request id can exist independently in tenant B.
        b_record, code = self.service.pilot_submit_deletion_request(
            principal_b, categories=['documents'], reason='synthetic beta',
            request_id=request_id)
        self.assertEqual(code, 201, b_record)
        self.assertEqual(
            (b_record['tenant_id'], b_record['categories'],
             b_record['status']),
            (self.tenant_b, ['documents'], 'pending'))
        a_again, code = self.service.pilot_get_deletion_request(
            principal_admin, request_id)
        self.assertEqual(
            (a_again['tenant_id'], a_again['categories']),
            (self.tenant_a, ['readings']))
        b_again, code = self.service.pilot_get_deletion_request(
            principal_b, request_id)
        self.assertEqual(
            (b_again['tenant_id'], b_again['categories']),
            (self.tenant_b, ['documents']))
        self.assertEqual(len(self.service.tenant_audit.query(
            self.tenant_a, action='deletion_request_submitted')), 2)
        self.assertEqual(len(self.service.tenant_audit.query(
            self.tenant_b, action='deletion_request_submitted')), 1)

        # No HTTP workflow routes were added (route inventory/OpenAPI scope):
        # unknown path remains 404, and legacy DELETE contracts stay untouched.
        output = io.StringIO()
        with redirect_stderr(output):
            status, payload, _headers, raw = self.request(
                'GET', '/api/pilot/deletion-requests', cookie=cookie_a)
        self.assertEqual(status, 404)
        self.assertEqual(payload['error'], 'Not found')
        self.assert_no_secret_text(raw.decode('utf-8'))
        self.assert_no_secret_text(output.getvalue())
        status, deleted, headers, raw = self.request(
            'DELETE', '/api/pilot/sites/site-a/readings', cookie=cookie_a,
            body={'confirm': 'site-a'})
        self.assertEqual(status, 200, deleted)
        self.assertEqual(
            deleted, {'status': 'deleted', 'site_id': 'site-a',
                      'deleted_count': 1})
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(
            self.service.pilot_store.export_readings(self.tenant_a, 'site-a'),
            [])
        # Legacy direct DELETE does not create or mutate deletion requests.
        after_list, code = self.service.pilot_list_deletion_requests(
            principal_admin)
        self.assertEqual(code, 200)
        self.assertEqual(after_list['count'], 2)
        status, legacy_payload, _headers, _raw = self.request(
            'GET', '/api/pilot/readings?site_id=site-a', cookie=cookie_a)
        self.assertEqual(status, 200, legacy_payload)
        self.assertEqual(legacy_payload, {'items': [], 'count': 0})


if __name__ == '__main__':
    unittest.main()

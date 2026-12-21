"""A298 focused backend tests: pilot API audit wiring + backup-drill service.

Synthetic temp SQLite/loopback only; no real customer data, secrets, network or
provider calls.  Covers tenant-scoped generic security audit rows for existing
pilot login/readings/CSV/feedback/delete mutations, non-blocking audit failure,
and tenant-scoped authenticated synthetic backup-drill status/run service
methods (HTTP route intentionally not added because the existing exact
OpenAPI/route-inventory contract tests require out-of-scope doc/test edits).
"""
from datetime import datetime, timedelta, timezone
import json
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from http.server import ThreadingHTTPServer

from corridor_lifeline import pilot_backup_drill
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.tenant_auth import AuthError, TenantAuthStore

TOKEN = 'k' * 32
PASSWORD_A = 'synthetic-A298-password-A-9f3a'
PASSWORD_B = 'synthetic-A298-password-B-8e2b'
EMAIL_A = 'synthetic-a298-alpha@example.invalid'
EMAIL_B = 'synthetic-a298-beta@example.invalid'
SECRET_FEEDBACK_MESSAGE = 'SYNTHETIC-A298-FEEDBACK-MESSAGE-SECRET-6c0d'
SECRET_CSV_SITE = 'synthetic-a298-csv-site-7d1c'


class PilotIntegrationCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant_a = self.service.auth.create_tenant('Synthetic A298 Tenant A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A298 Tenant B')
        self.user_a = self.service.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.user_b = self.service.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD_B, 'member')

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, method, path, *, body=None, cookie=None):
        headers = {
            'Host': self.base.split('//', 1)[1],
            'Origin': self.base,
            'X-AtlasIQ-Token': self.service.csrf,
        }
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        elif method in ('POST', 'DELETE'):
            data = b''
        request = Request(self.base + path, data=data, headers=headers, method=method)
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        raw = response.read()
        content_type = response.headers.get('Content-Type') or ''
        if 'json' in content_type and raw:
            payload = json.loads(raw.decode('utf-8'))
        else:
            payload = raw
        return response.status, payload, response.headers

    def login(self, email, password):
        status, payload, headers = self.request(
            'POST', '/api/pilot/login', body={'email': email, 'password': password})
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def principal(self, email, password):
        _token, principal = self.service.auth.authenticate(email, password)
        return principal

    @staticmethod
    def measured_at():
        return (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()

    @staticmethod
    def reading_body(site_id='site-a298-a'):
        return {
            'site_id': site_id, 'measured_at': PilotIntegrationCase.measured_at(),
            'tank_capacity_l': 500000, 'fuel_level_l': 185000,
            'burn_lph': 4200, 'reserve_l': 50000,
        }

    def actions(self, tenant_id, action=None):
        rows = self.service.tenant_audit.query(tenant_id, action=action, limit=500)
        return rows


class AuditWiringTests(PilotIntegrationCase):
    def test_login_reading_csv_feedback_delete_write_tenant_scoped_audit(self):
        cookie = self.login(EMAIL_A, PASSWORD_A)
        rows = self.actions(self.tenant_a, 'login_succeeded')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['tenant_id'], self.tenant_a)
        self.assertEqual(rows[0]['actor'], EMAIL_A)
        self.assertEqual(rows[0]['entity_id'], self.user_a)
        self.assertEqual(rows[0]['detail'], {'role': 'admin'})
        self.assertEqual(self.actions(self.tenant_b), [])

        status, created, _ = self.request(
            'POST', '/api/pilot/readings', body=self.reading_body(), cookie=cookie)
        self.assertEqual(status, 201, created)
        manual_rows = self.actions(self.tenant_a, 'data_import')
        self.assertEqual(len(manual_rows), 1)
        self.assertEqual(manual_rows[0]['detail'], {'source': 'manual', 'row_count': 1})
        self.assertEqual(manual_rows[0]['entity_id'], created['reading']['id'])

        csv_text = (
            'site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,'
            'next_delivery_at,next_delivery_l,delivery_confirmed\n'
            f'{SECRET_CSV_SITE},{self.measured_at()},500000,185000,4200,50000,,,\n'
        ).encode('utf-8')
        status, imported, _ = self.request(
            'POST', '/api/pilot/readings/import', body=None, cookie=cookie)
        # Raw CSV import uses text/csv, not JSON; use a direct request helper below.
        self.assertEqual(status, 400)
        status, imported, _headers = self._raw_import(cookie, csv_text)
        self.assertEqual(status, 201, imported)
        csv_rows = [row for row in self.actions(self.tenant_a, 'data_import')
                    if row['detail'].get('source') == 'csv']
        self.assertEqual(len(csv_rows), 1)
        self.assertEqual(csv_rows[0]['detail'], {'source': 'csv', 'row_count': 1, 'duplicates': 0})
        self.assertNotIn(SECRET_CSV_SITE, json.dumps(csv_rows[0]))

        status, feedback, _ = self.request(
            'POST', '/api/pilot/feedback',
            body={'category': 'bug', 'title': 'Synthetic A298 title',
                  'message': SECRET_FEEDBACK_MESSAGE}, cookie=cookie)
        self.assertEqual(status, 201, feedback)
        feedback_id = feedback['feedback']['id']
        feedback_rows = self.actions(self.tenant_a, 'feedback_created')
        self.assertEqual(len(feedback_rows), 1)
        self.assertEqual(feedback_rows[0]['entity_id'], feedback_id)
        self.assertEqual(feedback_rows[0]['detail'], {'category': 'bug', 'status': 'new'})
        self.assertNotIn(SECRET_FEEDBACK_MESSAGE, json.dumps(feedback_rows))
        status, updated, _ = self.request(
            'POST', '/api/pilot/feedback/status',
            body={'feedback_id': feedback_id, 'status': 'triaged'}, cookie=cookie)
        self.assertEqual(status, 200, updated)
        status_rows = self.actions(self.tenant_a, 'feedback_status_changed')
        self.assertEqual(len(status_rows), 1)
        self.assertEqual(status_rows[0]['entity_id'], feedback_id)
        self.assertEqual(status_rows[0]['detail'],
                         {'previous_status': 'new', 'status': 'triaged', 'category': 'bug'})
        self.assertNotIn(SECRET_FEEDBACK_MESSAGE, json.dumps(status_rows))

        status, deleted, _ = self.request(
            'DELETE', '/api/pilot/sites/site-a298-a/readings',
            body={'confirm': 'site-a298-a'}, cookie=cookie)
        self.assertEqual(status, 200, deleted)
        deletion_rows = self.actions(self.tenant_a, 'data_deletion')
        self.assertEqual(len(deletion_rows), 1)
        self.assertEqual(deletion_rows[0]['entity_id'], 'site-a298-a')
        self.assertEqual(deletion_rows[0]['detail'], {'deleted_count': 1})

        # Rejected mutation is also recorded with bounded reason/count only.
        invalid = {'site_id': '=bad-formula', 'measured_at': self.measured_at(),
                   'tank_capacity_l': 500000, 'fuel_level_l': 185000,
                   'burn_lph': 4200, 'reserve_l': 50000}
        status, rejected, _ = self.request(
            'POST', '/api/pilot/readings', body=invalid, cookie=cookie)
        self.assertEqual(status, 422, rejected)
        rejection_rows = self.actions(self.tenant_a, 'reading_rejected')
        self.assertEqual(len(rejection_rows), 1)
        self.assertEqual(rejection_rows[0]['detail']['reason'], 'validation_failed')
        self.assertNotIn('=bad-formula', json.dumps(rejection_rows))

        # Secrets never appear in tenant audit rows; existing domain audit still exists.
        audit_json = json.dumps(self.actions(self.tenant_a), sort_keys=True)
        for secret in (PASSWORD_A, cookie, self.service.csrf, SECRET_FEEDBACK_MESSAGE,
                       SECRET_CSV_SITE, '=bad-formula'):
            self.assertNotIn(secret, audit_json)
        self.assertEqual(self.actions(self.tenant_b), [])
        with sqlite3.connect(self.service.pilot_store.path) as db:
            raw_rows = json.dumps(db.execute(
                'SELECT * FROM tenant_audit_log ORDER BY id').fetchall(), sort_keys=True)
            existing_actions = {row[0] for row in db.execute(
                'SELECT DISTINCT action FROM pilot_audit')}
        self.assertNotIn(PASSWORD_A, raw_rows)
        self.assertNotIn(SECRET_FEEDBACK_MESSAGE, raw_rows)
        self.assertTrue({
            'reading_manual', 'reading_csv_import', 'feedback_created',
            'feedback_status_changed', 'data_deletion', 'reading_rejected',
        } <= existing_actions)
        self.assertTrue(self.service.tenant_audit.verify_chain()['ok'])
        self.assertGreaterEqual(self.service.tenant_audit.verify_chain()['checked'], 7)

    def _raw_import(self, cookie, raw):
        headers = {
            'Host': self.base.split('//', 1)[1],
            'Origin': self.base,
            'X-AtlasIQ-Token': self.service.csrf,
            'Cookie': cookie,
            'Content-Type': 'text/csv',
        }
        request = Request(self.base + '/api/pilot/readings/import', data=raw,
                          headers=headers, method='POST')
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        body = response.read()
        payload = json.loads(body.decode('utf-8'))
        return response.status, payload, response.headers

    def test_audit_is_tenant_isolated_and_forged_scope_writes_nothing(self):
        cookie_a = self.login(EMAIL_A, PASSWORD_A)
        cookie_b = self.login(EMAIL_B, PASSWORD_B)
        self.assertEqual(self.request('POST', '/api/pilot/readings',
                                      body=self.reading_body('site-a'), cookie=cookie_a)[0], 201)
        self.assertEqual(self.request('POST', '/api/pilot/readings',
                                      body=self.reading_body('site-b'), cookie=cookie_b)[0], 201)
        rows_a = self.actions(self.tenant_a)
        rows_b = self.actions(self.tenant_b)
        self.assertTrue(rows_a and rows_b)
        self.assertTrue(all(row['tenant_id'] == self.tenant_a for row in rows_a))
        self.assertTrue(all(row['tenant_id'] == self.tenant_b for row in rows_b))
        self.assertEqual({row['actor'] for row in rows_a}, {EMAIL_A})
        self.assertEqual({row['actor'] for row in rows_b}, {EMAIL_B})
        forged = dict(self.principal(EMAIL_A, PASSWORD_A))
        forged['tenant_id'] = self.tenant_b
        before_b = len(rows_b)
        self.assertFalse(self.service._audit_tenant_event(
            forged, 'forged_action', detail={'status': 'x'}))
        self.assertEqual(len(self.actions(self.tenant_b)), before_b)
        self.assertEqual(self.service.tenant_audit.query(self.tenant_b, action='forged_action'), [])
        self.assertTrue(self.service.tenant_audit.verify_chain()['ok'])

    def test_audit_failure_does_not_break_login_or_reading_mutation(self):
        cookie = self.login(EMAIL_A, PASSWORD_A)
        with mock.patch.object(self.service.tenant_audit, 'append',
                               side_effect=sqlite3.OperationalError('synthetic audit failure')):
            status, payload, _ = self.request(
                'POST', '/api/pilot/readings', body=self.reading_body(), cookie=cookie)
            self.assertEqual(status, 201, payload)
        # Existing pilot reading/audit behavior still succeeded.
        status, readings, _ = self.request('GET', '/api/pilot/readings', cookie=cookie)
        self.assertEqual(status, 200, readings)
        self.assertEqual(readings['count'], 1)
        with mock.patch.object(self.service.tenant_audit, 'append',
                               side_effect=sqlite3.OperationalError('synthetic audit failure')):
            status, login_payload, headers = self.request(
                'POST', '/api/pilot/login', body={'email': EMAIL_A, 'password': PASSWORD_A})
            self.assertEqual(status, 200, login_payload)
            self.assertIn('Set-Cookie', headers)

    def test_no_undocumented_backup_drill_http_route_was_added(self):
        cookie = self.login(EMAIL_A, PASSWORD_A)
        status, payload, _ = self.request('GET', '/api/pilot/backup-drill', cookie=cookie)
        self.assertEqual(status, 404)
        self.assertEqual(payload['error'], 'Not found')
        status, payload, _ = self.request(
            'POST', '/api/pilot/backup-drill/run', body={}, cookie=cookie)
        self.assertEqual(status, 404)
        self.assertEqual(payload['error'], 'Not found')


class BackupDrillServiceTests(PilotIntegrationCase):
    def test_status_and_run_are_authenticated_tenant_scoped_and_synthetic_only(self):
        principal_a = self.principal(EMAIL_A, PASSWORD_A)
        principal_b = self.principal(EMAIL_B, PASSWORD_B)
        initial, status = self.service.pilot_backup_drill_status(principal_a)
        self.assertEqual(status, 200)
        self.assertEqual(initial['status'], 'not_run')
        self.assertIs(initial['synthetic_only'], True)
        self.assertEqual(initial['run_count'], 0)
        self.assertIsNone(initial['last_report'])
        self.assertIsNone(initial['error'])
        self.assertEqual(self.service.pilot_backup_drill_status(principal_b)[0]['status'], 'not_run')

        result, status = self.service.pilot_backup_drill_run(principal_a, {})
        self.assertEqual(status, 200, result)
        self.assertEqual(result['status'], 'pass')
        self.assertIs(result['synthetic_only'], True)
        self.assertEqual(result['run_count'], 1)
        self.assertIsNone(result['error'])
        self.assertIsNotNone(result['started_at'])
        self.assertIsNotNone(result['finished_at'])
        report = result['last_report']
        self.assertEqual(report['status'], 'pass')
        self.assertIs(report['synthetic_only'], True)
        self.assertIs(report['encrypted'], False)
        self.assertEqual(report['counts']['tenants'], 2)
        self.assertEqual(report['counts']['readings'], 6)
        self.assertTrue(report['checks'] and all(report['checks'].values()))
        response_json = json.dumps(result, sort_keys=True)
        for marker in (*pilot_backup_drill.SECRET_MARKERS, PASSWORD_A, PASSWORD_B,
                       EMAIL_A, EMAIL_B, self.service.csrf, self.tmp.name):
            self.assertNotIn(marker, response_json)
        after_a, status = self.service.pilot_backup_drill_status(principal_a)
        self.assertEqual(status, 200)
        self.assertEqual(after_a['status'], 'pass')
        self.assertEqual(after_a['run_count'], 1)
        self.assertEqual(after_a['last_report'], report)
        after_b, status = self.service.pilot_backup_drill_status(principal_b)
        self.assertEqual(status, 200)
        self.assertEqual(after_b['status'], 'not_run')
        self.assertEqual(after_b['run_count'], 0)
        self.assertIsNone(after_b['last_report'])
        audit_a = self.actions(self.tenant_a, 'backup_drill_run')
        self.assertEqual(len(audit_a), 1)
        self.assertEqual(audit_a[0]['detail'], {'status': 'pass'})
        self.assertEqual(self.actions(self.tenant_b, 'backup_drill_run'), [])
        self.assertTrue(self.service.tenant_audit.verify_chain()['ok'])

    def test_drill_run_auth_body_validation_rate_limit_concurrency_and_failure_sanitized(self):
        principal_a = self.principal(EMAIL_A, PASSWORD_A)
        principal_b = self.principal(EMAIL_B, PASSWORD_B)
        forged = dict(principal_a)
        forged['tenant_id'] = self.tenant_b
        for bad_principal in (None, {}, forged, {'tenant_id': self.tenant_a}):
            with self.subTest(principal=bad_principal):
                with self.assertRaises(AuthError):
                    self.service.pilot_backup_drill_run(bad_principal, {})
                with self.assertRaises(AuthError):
                    self.service.pilot_backup_drill_status(bad_principal)
        self.assertEqual(self.service.pilot_backup_drill_run(principal_a, {'work_dir': '/tmp/x'})[0],
                         {'error': 'Backup drill takes no parameters'})
        self.assertEqual(self.service.pilot_backup_drill_run(principal_a, ['bad'])[0],
                         {'error': 'Send a bounded JSON body'})

        fake_report = {
            'status': 'pass', 'synthetic_only': True, 'engine': 'synthetic-test',
            'manifest': 'manifest.json', 'encrypted': False,
            'backup_files': {}, 'counts': {'tenants': 2, 'readings': 6},
            'tables': {}, 'refusals': {'corrupt': {'refused': True},
                                       'truncated': {'refused': True}},
            'checks': {'all_ok': True},
        }
        self.service.pilot_backup_drill_limit = 1
        with mock.patch.object(pilot_backup_drill, 'run_backup_restore_drill',
                               return_value=fake_report) as drill:
            result, status = self.service.pilot_backup_drill_run(principal_a, {})
        self.assertEqual(status, 200, result)
        self.assertEqual(result['last_report'], fake_report)
        self.assertEqual(drill.call_count, 1)
        limited, status = self.service.pilot_backup_drill_run(principal_a, {})
        self.assertEqual(status, 429)
        self.assertIn('Too many backup drill requests', limited['error'])
        self.assertEqual(self.service.pilot_backup_drill_run(principal_a, {})[0]['error'],
                         'Too many backup drill requests; wait one minute')

        # Concurrency lock returns generic busy without running/leaking state.
        self.service.pilot_backup_drill_limit = 5
        self.assertTrue(self.service._backup_drill_run_lock.acquire(blocking=False))
        try:
            busy, status = self.service.pilot_backup_drill_run(principal_b, {})
        finally:
            self.service._backup_drill_run_lock.release()
        self.assertEqual(status, 409)
        self.assertEqual(busy, {'error': 'Backup drill already running; retry shortly'})
        self.assertEqual(self.service.pilot_backup_drill_status(principal_b)[0]['status'], 'not_run')

        # Failure path never echoes exception text/markers; state fails closed.
        secret_message = 'SYNTHETIC-A298-DRILL-ERROR-SECRET password=TOP-SECRET'
        with mock.patch.object(pilot_backup_drill, 'run_backup_restore_drill',
                               side_effect=pilot_backup_drill.DrillError(secret_message)):
            failed, status = self.service.pilot_backup_drill_run(principal_b, {})
        self.assertEqual(status, 503)
        self.assertEqual(failed['status'], 'fail')
        self.assertEqual(failed['error'], 'Synthetic backup drill failed')
        self.assertIsNone(failed['last_report'])
        self.assertNotIn(secret_message, json.dumps(failed))
        self.assertNotIn('TOP-SECRET', json.dumps(failed))
        failed_status, status = self.service.pilot_backup_drill_status(principal_b)
        self.assertEqual(status, 200)
        self.assertEqual(failed_status['status'], 'fail')
        self.assertEqual(failed_status['error'], 'Synthetic backup drill failed')
        self.assertEqual(failed_status['run_count'], 1)
        audit_b = self.actions(self.tenant_b, 'backup_drill_run')
        self.assertEqual(len(audit_b), 1)
        self.assertEqual(audit_b[0]['detail'], {'status': 'fail'})
        self.assertNotIn('TOP-SECRET', json.dumps(audit_b))
        self.assertTrue(self.service.tenant_audit.verify_chain()['ok'])

    def test_drill_state_and_audit_log_share_existing_pilot_database(self):
        self.assertEqual(self.service.tenant_audit.path, self.service.pilot_store.path)
        with sqlite3.connect(self.service.pilot_store.path) as db:
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn('tenant_audit_log', tables)
        self.assertIn('pilot_readings', tables)
        self.assertIn('pilot_audit', tables)
        self.assertIn('pilot_feedback', tables)


if __name__ == '__main__':
    unittest.main()

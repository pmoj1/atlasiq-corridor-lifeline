"""A487: pilot storage-failure-mode gate proof.

PILOT-GATE backend tests only; synthetic loopback + disposable private SQLite
only (no real data, customers, email delivery, provider calls, deployment,
network or secrets). Audited existing SQLite/store error handling read-only
first: handler reply/logging, tenant-scoped stores, and atomic transactions.

Real gap found and fixed by A487 (smallest backend change): in
``Handler.do_DELETE`` the ``pilot_gate`` rate/quota call ran outside the
``try`` that catches SQLite/OSError failures. When the pilot database was
locked, corrupt or truncated, ``DELETE /api/pilot/sites/{site_id}/readings``
raised an uncaught ``sqlite3.Error`` from the usage-quota lookup, closing the
connection without a response and printing a traceback. The call was moved
inside that existing guarded ``try`` (no other endpoint/module/OpenAPI edit),
so DELETE now returns the fixed generic
``503 {"error":"Storage unavailable; deletion was not confirmed","request_id":...}``
with one clean structured log line, no traceback, and no deletion.

Deterministic fault fixtures prove locked/busy database, read-only storage
(injected SQLite read-only enforcement across service connections so the
proof runs under root as well as non-root, plus read-only file mode), and
corrupt/truncated ``pilot.sqlite3`` each fail closed with fixed secret-free
503 envelopes, no partial writes, no path / SQLite text / stack-trace / secret
leakage in API responses or structured logs, and recover fully once the fault
clears. Read-only modes may still serve safe reads (and
``GET /api/pilot/export.csv`` fails closed because it writes an audit row);
all mutations fail closed and leave state unchanged.
"""

from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import unittest

from corridor_lifeline.mining_server import MiningService

TOKEN = 'w' * 32
EMAIL = 'synthetic.a487.admin@example.invalid'
PASSWORD = 'synthetic-a487-password-1'
SECRET_MARKER = 'SYNTHETIC-A487-STORAGE-SECRET-9137'
SITE_SEED = 'synthetic-a487-seed-site'
SITE_ATTEMPT = SECRET_MARKER + '-attempt-site'
SITE_RECOVER = 'synthetic-a487-recovered-site'
ACCOUNT_SEED = 'Synthetic A487 Seed Account'
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')
STORAGE_ERRORS = {
    'Storage unavailable',
    'Storage unavailable; no successful save confirmed',
    'Storage unavailable; deletion was not confirmed',
    'Storage unavailable; no successful import confirmed',
}
LEAK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'sqlite', 'OperationalError',
    'DatabaseError', 'RuntimeError', 'pilot.sqlite3', 'auth.sqlite3',
    'database is locked', 'readonly', 'malformed', 'disk I/O',
    'unable to open', 'not a database', 'Exception occurred',
)


class PilotStorageFailureGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.pilot_path = self.root / 'pilot.sqlite3'
        self.auth_path = self.root / 'auth.sqlite3'
        self.service = MiningService(
            str(self.root), TOKEN, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.port = self.server.server_port
        self.base = f'http://127.0.0.1:{self.port}'

        self.tenant = self.service.auth.create_tenant(
            'Synthetic A487 Storage Operator')
        self.service.auth.create_user(
            self.tenant, EMAIL, PASSWORD, 'admin')
        self.cookie = self.login()

        self.alias = self.service._pilot_module_tenant_key(self.tenant)
        self.measured_at = (
            datetime.now(timezone.utc) - timedelta(minutes=10)
        ).isoformat()
        stored = self.service.pilot_store.insert_readings(
            self.tenant,
            [self.reading_body(SITE_SEED)], actor=EMAIL, source='manual')
        self.seed_reading_id = stored[0]['reading']['id']
        self.feedback_id = self.service.feedback_store.create_feedback(
            self.tenant,
            {'category': 'bug', 'title': 'Synthetic A487 Feedback',
             'message': 'synthetic-a487-feedback'},
            actor=EMAIL)['id']
        invite = self.service.pilot_invites.create_invite(
            self.alias, role='member', actor=EMAIL, actor_role='admin')
        self.invite_id = invite['invite']['invite_id']
        reset = self.service.pilot_password_resets.request_reset(
            self.alias, account_label=ACCOUNT_SEED, actor=EMAIL)
        self.reset_id = reset['reset']['reset_id']
        self.baseline = self.snapshot()

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def login(self):
        status, payload, headers, _raw = self.request(
            'POST', '/api/pilot/login', body={
                'email': EMAIL, 'password': PASSWORD}, cookie='')
        self.assertEqual(status, 200, payload)
        return headers['set-cookie'].split(';', 1)[0]

    def request(self, method, path, *, body=None, raw=None, headers=None,
                cookie=None):
        merged = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie is None:
            cookie = self.cookie
        if cookie:
            merged['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            merged.setdefault('Content-Type', 'application/json')
        merged.update(headers or {})
        connection = HTTPConnection('127.0.0.1', self.port, timeout=15)
        try:
            connection.request(method, path, body=data, headers=merged)
            response = connection.getresponse()
            raw_body = response.read()
            status = response.status
            response_headers = {
                key.lower(): value for key, value in response.getheaders()}
        finally:
            connection.close()
        ctype = response_headers.get('content-type', '')
        payload = (
            json.loads(raw_body.decode('utf-8'))
            if 'json' in ctype and raw_body else raw_body)
        return status, payload, response_headers, raw_body

    def reading_body(self, site_id):
        return {
            'site_id': site_id,
            'measured_at': self.measured_at,
            'tank_capacity_l': 500000,
            'fuel_level_l': 185000,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }

    def snapshot(self):
        tables = {
            self.auth_path: [
                'users', 'sessions', 'auth_audit'],
            self.pilot_path: [
                'pilot_readings', 'pilot_audit', 'pilot_feedback',
                'pilot_invites', 'pilot_invite_events',
                'pilot_password_resets', 'pilot_password_reset_events',
                'pilot_usage_events', 'pilot_usage_counters',
                'tenant_audit_log',
            ],
        }
        result = {}
        for path, names in tables.items():
            uri = 'file:' + str(path) + '?mode=ro'
            connection = sqlite3.connect(uri, uri=True, timeout=2)
            try:
                for name in names:
                    result[name] = connection.execute(
                        f'SELECT COUNT(*) FROM {name}').fetchone()[0]
            finally:
                connection.close()
        return result

    def set_busy_timeout(self, ms):
        for value in vars(self.service).values():
            db = getattr(value, '_db', None)
            if isinstance(db, sqlite3.Connection):
                try:
                    db.execute(f'PRAGMA busy_timeout={int(ms)}')
                except sqlite3.Error:
                    pass

    def set_pilot_query_only(self, enabled):
        for value in vars(self.service).values():
            db = getattr(value, '_db', None)
            if not isinstance(db, sqlite3.Connection):
                continue
            try:
                files = [
                    row[2] for row in db.execute('PRAGMA database_list')]
            except sqlite3.Error:
                continue
            if str(self.pilot_path) in files:
                db.execute(
                    f'PRAGMA query_only={"ON" if enabled else "OFF"}')

    def set_all_store_query_only(self, enabled):
        """Inject SQLite read-only writes across every service connection.

        Root (uid 0) bypasses POSIX directory permission bits, so chmod 0555
        cannot prove read-only-storage fail-closed behavior when tests run as
        root. PRAGMA query_only makes every write on the existing private
        auth/pilot connections fail with the SQLite read-only error while
        reads still work; this is the same failure class as an unwritable
        journal directory and runs identically for any uid.
        """
        for value in vars(self.service).values():
            db = getattr(value, '_db', None)
            if isinstance(db, sqlite3.Connection):
                try:
                    db.execute(
                        f'PRAGMA query_only={"ON" if enabled else "OFF"}')
                except sqlite3.Error:
                    pass

    def assert_no_leak(self, text):
        lowered = text.lower()
        for marker in LEAK_MARKERS:
            self.assertNotIn(marker.lower(), lowered)
        for secret in (
            str(self.root), str(self.pilot_path), str(self.auth_path),
            SECRET_MARKER, EMAIL, PASSWORD, TOKEN, self.service.csrf,
            ACCOUNT_SEED,
        ):
            self.assertNotIn(secret, text)
            self.assertNotIn(secret.lower(), lowered)

    def assert_storage_error(self, response, expected_error):
        status, payload, headers, raw_body = response
        self.assertEqual(status, 503, payload)
        self.assertIsInstance(payload, dict, payload)
        self.assertEqual(set(payload), {'error', 'request_id'}, payload)
        self.assertEqual(payload['error'], expected_error)
        self.assertIn(payload['error'], STORAGE_ERRORS)
        self.assertRegex(payload.get('request_id', ''), REQUEST_ID_RE)
        self.assertEqual(payload['request_id'], headers.get('x-request-id'))
        self.assertTrue(
            headers.get('content-type', '').startswith('application/json'))
        self.assertNotIn('set-cookie', headers)
        self.assertEqual(headers.get('cache-control'), 'no-store')
        self.assertEqual(headers.get('x-content-type-options'), 'nosniff')
        self.assertLess(len(raw_body), 2048)
        text = raw_body.decode('utf-8', 'replace')
        self.assert_no_leak(text)
        self.assertNotIn(SECRET_MARKER, text)

    def assert_clean_logs(self, raw_log, expected_routes):
        lines = [line for line in raw_log.splitlines() if line.strip()]
        self.assertEqual(len(lines), len(expected_routes), raw_log)
        for line, route in zip(lines, expected_routes):
            self.assertNotIn('Traceback', line)
            self.assertNotIn('Exception occurred', line)
            record = json.loads(line)
            self.assertEqual(set(record), {
                'request_id', 'route', 'status', 'error_class'})
            self.assertRegex(record['request_id'], REQUEST_ID_RE)
            self.assertEqual(record['route'], route)
            self.assertEqual(record['status'], 503)
            self.assertEqual(record['error_class'], 'StorageUnavailable')
            text = json.dumps(record)
            self.assert_no_leak(text)
            self.assertNotIn(SECRET_MARKER, text)

    def run_cases(self, cases):
        """cases: (label, method, path, body, status, error_or_None, log_route)."""
        responses = {}
        expected_routes = []
        output = io.StringIO()
        with redirect_stderr(output):
            for label, method, path, body, status, error, route in cases:
                response = self.request(method, path, body=body)
                responses[label] = response
                if status == 503:
                    self.assert_storage_error(response, error)
                    expected_routes.append(route)
                else:
                    self.assertEqual(response[0], status, response[1])
                    self.assertIsInstance(response[1], dict, response[1])
        self.assert_clean_logs(output.getvalue(), expected_routes)
        return responses

    def database_fault_cases(self):
        return [
            ('get_readings', 'GET', '/api/pilot/readings', None, 503,
             'Storage unavailable', '/api/pilot/readings'),
            ('get_sites', 'GET', '/api/pilot/sites', None, 503,
             'Storage unavailable', '/api/pilot/sites'),
            ('get_audit', 'GET', '/api/pilot/audit', None, 503,
             'Storage unavailable', '/api/pilot/audit'),
            ('get_feedback', 'GET', '/api/pilot/feedback', None, 503,
             'Storage unavailable', '/api/pilot/feedback'),
            ('get_feedback_summary', 'GET',
             '/api/pilot/feedback/summary', None, 503,
             'Storage unavailable', '/api/pilot/feedback/summary'),
            ('get_invites', 'GET', '/api/pilot/invites', None, 503,
             'Storage unavailable', '/api/pilot/invites'),
            ('get_export', 'GET', '/api/pilot/export.csv', None, 503,
             'Storage unavailable', '/api/pilot/export.csv'),
            ('post_reading', 'POST', '/api/pilot/readings',
             self.reading_body(SITE_ATTEMPT), 503,
             'Storage unavailable; no successful save confirmed',
             '/api/pilot/readings'),
            ('post_feedback', 'POST', '/api/pilot/feedback',
             {'category': 'bug',
              'message': 'synthetic storage failure ' + SECRET_MARKER},
             503, 'Storage unavailable; no successful save confirmed',
             '/api/pilot/feedback'),
            ('post_feedback_status', 'POST', '/api/pilot/feedback/status',
             {'feedback_id': self.feedback_id, 'status': 'triaged'}, 503,
             'Storage unavailable; no successful save confirmed',
             '/api/pilot/feedback/status'),
            ('post_invite', 'POST', '/api/pilot/invites',
             {'role': 'member'}, 503,
             'Storage unavailable; no successful save confirmed',
             '/api/pilot/invites'),
            ('post_reset', 'POST', '/api/pilot/password-resets',
             {'account_label': 'Synthetic A487 Storage Account'}, 503,
             'Storage unavailable; no successful save confirmed',
             '/api/pilot/password-resets'),
            ('delete_readings', 'DELETE',
             f'/api/pilot/sites/{SITE_SEED}/readings',
             {'confirm': SITE_SEED}, 503,
             'Storage unavailable; deletion was not confirmed',
             '/api/pilot/sites/{site_id}/readings'),
        ]

    def readonly_cases(self, *, logout_blocked):
        cases = []
        for label, path, route in (
            ('get_readings', '/api/pilot/readings', '/api/pilot/readings'),
            ('get_sites', '/api/pilot/sites', '/api/pilot/sites'),
            ('get_audit', '/api/pilot/audit', '/api/pilot/audit'),
            ('get_feedback', '/api/pilot/feedback', '/api/pilot/feedback'),
            ('get_feedback_summary', '/api/pilot/feedback/summary',
             '/api/pilot/feedback/summary'),
            ('get_invites', '/api/pilot/invites', '/api/pilot/invites'),
        ):
            cases.append((label, 'GET', path, None, 200, None, route))
        cases.extend([
            ('get_export', 'GET', '/api/pilot/export.csv', None, 503,
             'Storage unavailable', '/api/pilot/export.csv'),
            ('post_reading', 'POST', '/api/pilot/readings',
             self.reading_body(SITE_ATTEMPT), 503,
             'Storage unavailable; no successful save confirmed',
             '/api/pilot/readings'),
            ('post_feedback', 'POST', '/api/pilot/feedback',
             {'category': 'bug',
              'message': 'synthetic storage failure ' + SECRET_MARKER},
             503, 'Storage unavailable; no successful save confirmed',
             '/api/pilot/feedback'),
            ('post_feedback_status', 'POST', '/api/pilot/feedback/status',
             {'feedback_id': self.feedback_id, 'status': 'triaged'}, 503,
             'Storage unavailable; no successful save confirmed',
             '/api/pilot/feedback/status'),
            ('post_invite', 'POST', '/api/pilot/invites',
             {'role': 'member'}, 503, 'Storage unavailable',
             '/api/pilot/invites'),
            ('post_reset', 'POST', '/api/pilot/password-resets',
             {'account_label': 'Synthetic A487 Storage Account'}, 503,
             'Storage unavailable', '/api/pilot/password-resets'),
            ('delete_readings', 'DELETE',
             f'/api/pilot/sites/{SITE_SEED}/readings',
             {'confirm': SITE_SEED}, 503,
             'Storage unavailable; deletion was not confirmed',
             '/api/pilot/sites/{site_id}/readings'),
        ])
        if logout_blocked:
            cases.append((
                'logout', 'POST', '/api/pilot/logout', {}, 503,
                'Storage unavailable; no successful save confirmed',
                '/api/pilot/logout'))
        return cases

    def assert_readonly_reads_are_own_data(self, responses):
        self.assertEqual(responses['get_readings'][1]['count'], 1)
        self.assertEqual(
            responses['get_readings'][1]['items'][0]['id'],
            self.seed_reading_id)
        self.assertEqual(
            responses['get_sites'][1]['items'][0]['site_id'], SITE_SEED)
        self.assertIn('items', responses['get_audit'][1])
        self.assertEqual(
            responses['get_feedback'][1]['items'][0]['id'],
            self.feedback_id)
        self.assertEqual(responses['get_feedback_summary'][1]['total'], 1)
        self.assertEqual(
            responses['get_invites'][1]['items'][0]['invite_id'],
            self.invite_id)

    def assert_snapshot_unchanged(self):
        self.assertEqual(self.snapshot(), self.baseline)

    def exercise_recovery(self, *, expect_session_active=True):
        if expect_session_active:
            status, payload, _headers, _raw = self.request(
                'GET', '/api/pilot/session')
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload['principal']['tenant_id'], self.tenant)
        status, payload, _headers, _raw = self.request(
            'GET', '/api/pilot/readings')
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['count'], 1)
        status, payload, _headers, _raw = self.request(
            'POST', '/api/pilot/readings',
            body=self.reading_body(SITE_RECOVER))
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload['reading']['site_id'], SITE_RECOVER)
        self.assertEqual(payload['reading']['tenant_id'], self.tenant)
        status, payload, _headers, _raw = self.request(
            'POST', '/api/pilot/feedback',
            body={'category': 'improvement',
                  'message': 'synthetic A487 recovery feedback'})
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload['feedback']['status'], 'new')
        status, payload, _headers, _raw = self.request(
            'POST', '/api/pilot/invites', body={'role': 'member'})
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload['invite']['status'], 'active')
        status, payload, _headers, _raw = self.request(
            'POST', '/api/pilot/password-resets',
            body={'account_label': 'Synthetic A487 Recovery Account'})
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload['reset']['status'], 'active')
        status, payload, _headers, _raw = self.request(
            'DELETE', f'/api/pilot/sites/{SITE_RECOVER}/readings',
            body={'confirm': SITE_RECOVER})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['status'], 'deleted')
        self.assertEqual(payload['deleted_count'], 1)
        status, payload, headers, _raw = self.request(
            'POST', '/api/pilot/logout', body={})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['status'], 'signed_out')
        self.assertIn('Max-Age=0', headers.get('set-cookie', ''))
        status, payload, _headers, _raw = self.request(
            'GET', '/api/pilot/session')
        self.assertEqual(status, 401, payload)

    def test_locked_busy_database_fails_closed_no_partial_and_recovers(self):
        self.set_busy_timeout(25)
        lock = sqlite3.connect(str(self.pilot_path), timeout=1)
        try:
            lock.execute('BEGIN EXCLUSIVE')
            self.run_cases(self.database_fault_cases())
        finally:
            lock.rollback()
            lock.close()
        self.assert_snapshot_unchanged()
        self.exercise_recovery()

    def test_read_only_directory_fails_closed_for_writes_and_recovers(self):
        # Root-proof read-only storage fixture: POSIX chmod 0555 on the data
        # directory is bypassed by uid 0, so instead inject SQLite read-only
        # write failure across all service connections (auth + pilot and
        # shared stores). Reads remain available and journal-backed writes
        # fail with SQLite's readonly error, exercising the same fail-closed
        # paths without relying on filesystem permissions.
        self.set_all_store_query_only(True)
        try:
            responses = self.run_cases(self.readonly_cases(logout_blocked=True))
        finally:
            self.set_all_store_query_only(False)
        self.assert_readonly_reads_are_own_data(responses)
        self.assert_snapshot_unchanged()
        # The rejected logout must not have cleared the cookie/session.
        self.exercise_recovery(expect_session_active=True)

    def test_read_only_file_mode_fails_closed_for_writes_and_recovers(self):
        # Existing POSIX open fds can remain writable after chmod; SQLite
        # read-only database mode (query_only, SQLITE_READONLY) plus file mode
        # 0400 deterministically exercises the read-only-file failure path.
        os.chmod(self.pilot_path, 0o400)
        self.set_pilot_query_only(True)
        try:
            responses = self.run_cases(
                self.readonly_cases(logout_blocked=False))
        finally:
            self.set_pilot_query_only(False)
            os.chmod(self.pilot_path, 0o600)
        self.assert_readonly_reads_are_own_data(responses)
        self.assert_snapshot_unchanged()
        self.exercise_recovery(expect_session_active=True)

    def test_corrupt_database_file_fails_closed_no_partial_and_recovers(self):
        original = self.pilot_path.read_bytes()
        corrupt = (
            b'SYNTHETIC-A487-CORRUPT-DATABASE-' +
            SECRET_MARKER.encode('ascii') + b'-' + b'x' * 128)
        observed = None
        try:
            self.pilot_path.write_bytes(corrupt)
            self.run_cases(self.database_fault_cases())
            observed = self.pilot_path.read_bytes()
        finally:
            self.pilot_path.write_bytes(original)
        self.assertEqual(observed, corrupt)
        self.assertEqual(self.pilot_path.read_bytes(), original)
        self.assert_snapshot_unchanged()
        self.exercise_recovery()

    def test_truncated_database_file_fails_closed_no_partial_and_recovers(self):
        original = self.pilot_path.read_bytes()
        truncated = original[:4096]
        self.assertLess(len(truncated), len(original))
        observed = None
        try:
            self.pilot_path.write_bytes(truncated)
            self.run_cases(self.database_fault_cases())
            observed = self.pilot_path.read_bytes()
        finally:
            self.pilot_path.write_bytes(original)
        self.assertEqual(observed, truncated)
        self.assertEqual(self.pilot_path.read_bytes(), original)
        self.assert_snapshot_unchanged()
        self.exercise_recovery()


if __name__ == '__main__':
    unittest.main()

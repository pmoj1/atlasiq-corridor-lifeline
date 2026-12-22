"""A480: malformed-input and payload-limit robustness gate proof.

PILOT-GATE backend tests only; synthetic loopback + disposable private SQLite
only (no real people, customers, email delivery, provider calls, deployment,
secrets or external network). Audited request handling in
``corridor_lifeline/mining_server.py`` and tenant validation modules first.

Real gap found and fixed by A480 (smallest backend change): a deeply nested
JSON body to ``DELETE /api/pilot/sites/{site_id}/readings`` raised an uncaught
``RecursionError`` in the DELETE JSON parser, closing the connection with no
response and writing a traceback to stderr. Added ``RecursionError`` to that
parser's existing fixed 400 error handler in ``mining_server.py`` (no other
backend/route/OpenAPI edits).

Tests prove malformed JSON, duplicate keys, non-finite numbers, invalid UTF-8,
deeply nested JSON, wrong/missing content types, oversized bodies, overlong
fields, strict unexpected extra fields (invite/reset routes whose contract
rejects them), and non-object bodies return fixed secret-free 4xx error
envelopes with ``error`` + matching ``request_id`` (no 500s, no stack traces,
no payload/secret echo, no Set-Cookie, no state mutation) on representative
pilot routes: invites create/resend/revoke, password-reset request/consume,
manual readings, CSV import, feedback create/status, and site-reading DELETE.
Documented ignored session-derived fields (e.g. tenant_id/actor on readings,
feedback and deletion) are not treated as malformed here; existing contract
tests cover that behaviour.
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import io
import json
import re
import tempfile
import threading
import unittest

from corridor_lifeline import fuel_ingestion
from corridor_lifeline.mining_server import MAX_BODY, MAX_CSV_BODY, MiningService

TOKEN = 'y' * 32
EMAIL = 'synthetic.a480.admin@example.invalid'
PASSWORD = 'synthetic-a480-password-1'
SECRET_MARKER = 'SYNTHETIC-A480-SECRET-MARKER-9137'
SECRET_EMAIL = 'synthetic.a480.secret@example.invalid'
SECRET_PASSWORD = 'synthetic-a480-secret-password-2'
SITE_A = 'synthetic-a480-alpha-site'
ACCOUNT_LABEL = 'Synthetic A480 Account'
PILOT_BAD_JSON = (
    'Invalid request. Check required fields and send one bounded JSON object.')
BOUNDED_BODY = 'Send a bounded JSON body'
DELETE_INVALID = 'Invalid request'
CSV_BAD_TYPE = 'Send a UTF-8 CSV body (Content-Type: text/csv)'
CSV_BAD_SIZE = 'CSV must be 1–1000000 bytes'
CSV_BAD_UTF8 = 'CSV must be valid UTF-8'
CSV_ROW_ERROR = 'CSV contains row errors; no rows imported'
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')
LEAK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError',
    'Exception occurred during processing of request',
)


class PilotMalformedInputGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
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
            'Synthetic A480 Malformed Gate Operator')
        self.service.auth.create_user(
            self.tenant, EMAIL, PASSWORD, 'admin')
        self.cookie = self.login()

        self.alias = self.service._pilot_module_tenant_key(self.tenant)
        self.measured_at = (
            datetime.now(timezone.utc) - timedelta(minutes=10)
        ).isoformat()
        stored = self.service.pilot_store.insert_readings(
            self.tenant,
            [{'site_id': SITE_A, 'measured_at': self.measured_at,
              'tank_capacity_l': 500000, 'fuel_level_l': 185000,
              'burn_lph': 4200, 'reserve_l': 50000}],
            actor=EMAIL, source='manual')
        self.reading_id = stored[0]['reading']['id']
        self.feedback_id = self.service.feedback_store.create_feedback(
            self.tenant,
            {'category': 'bug', 'title': 'Synthetic A480 Feedback',
             'message': 'synthetic-a480-feedback-message'},
            actor=EMAIL)['id']
        invite = self.service.pilot_invites.create_invite(
            self.alias, role='member', actor=EMAIL, actor_role='admin')
        self.invite_id = invite['invite']['invite_id']
        self.invite_token = invite['invite_token']
        reset = self.service.pilot_password_resets.request_reset(
            self.alias, account_label=ACCOUNT_LABEL, actor=EMAIL)
        self.reset_id = reset['reset']['reset_id']
        self.reset_token = reset['reset_token']
        self.baseline = self.snapshot()

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def login(self):
        status, payload, headers, _raw = self.raw_request(
            'POST', '/api/pilot/login',
            raw=json.dumps({'email': EMAIL, 'password': PASSWORD}).encode(),
            headers={'Content-Type': 'application/json'}, cookie='')
        self.assertEqual(status, 200, payload)
        return headers['set-cookie'].split(';', 1)[0]

    def raw_request(self, method, path, *, raw=None, headers=None, cookie=None):
        merged = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie is None:
            cookie = self.cookie
        if cookie:
            merged['Cookie'] = cookie
        merged.update(headers or {})
        connection = HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            connection.request(method, path, body=raw, headers=merged)
            response = connection.getresponse()
            body = response.read()
            status = response.status
            response_headers = {
                key.lower(): value for key, value in response.getheaders()}
        finally:
            connection.close()
        ctype = response_headers.get('content-type', '')
        payload = (
            json.loads(body.decode('utf-8'))
            if 'json' in ctype and body else body)
        return status, payload, response_headers, body

    def snapshot(self):
        def count(db, table):
            return db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]

        return {
            'users': count(self.service.auth._db, 'users'),
            'sessions': count(self.service.auth._db, 'sessions'),
            'readings': count(self.service.pilot_store._db, 'pilot_readings'),
            'feedback': count(
                self.service.feedback_store._db, 'pilot_feedback'),
            'invites': count(
                self.service.pilot_invites._db, 'pilot_invites'),
            'invite_events': count(
                self.service.pilot_invites._db, 'pilot_invite_events'),
            'resets': count(
                self.service.pilot_password_resets._db,
                'pilot_password_resets'),
            'reset_events': count(
                self.service.pilot_password_resets._db,
                'pilot_password_reset_events'),
        }

    def assert_rejection(self, response, status, error, *,
                         expected_keys=('error', 'request_id'),
                         secrets=()):
        code, payload, headers, raw_body = response
        self.assertEqual(code, status, payload)
        self.assertIsInstance(payload, dict, payload)
        self.assertEqual(set(payload), set(expected_keys), payload)
        self.assertEqual(payload['error'], error)
        self.assertRegex(payload.get('request_id', ''), REQUEST_ID_RE)
        self.assertEqual(payload['request_id'], headers.get('x-request-id'))
        self.assertTrue(
            headers.get('content-type', '').startswith('application/json'))
        self.assertNotIn('set-cookie', headers)
        self.assertEqual(headers.get('x-content-type-options'), 'nosniff')
        self.assertLess(len(raw_body), 4096)
        text = raw_body.decode('utf-8', 'replace')
        for secret in (
            SECRET_MARKER, SECRET_EMAIL, SECRET_PASSWORD, PASSWORD,
            TOKEN, self.service.csrf, *secrets,
        ):
            self.assertNotIn(secret, text)
        for marker in LEAK_MARKERS:
            self.assertNotIn(marker, text)
        return payload, headers

    def assert_logs_clean(self, output, allowed_routes, allowed_statuses=(400, 401, 422)):
        lines = [line for line in output.splitlines() if line.strip()]
        for line in lines:
            self.assertNotIn('Traceback', line)
            self.assertNotIn('Exception occurred', line)
            record = json.loads(line)
            self.assertEqual(set(record), {
                'request_id', 'route', 'status', 'error_class'})
            self.assertRegex(record['request_id'], REQUEST_ID_RE)
            self.assertIn(record['route'], allowed_routes)
            self.assertIn(record['status'], allowed_statuses)
            blob = json.dumps(record)
            for secret in (
                SECRET_MARKER, SECRET_EMAIL, SECRET_PASSWORD, PASSWORD,
                TOKEN, self.service.csrf,
            ):
                self.assertNotIn(secret, blob)
            for marker in LEAK_MARKERS:
                self.assertNotIn(marker, blob)
        return len(lines)

    def routes(self):
        return [
            ('invites-create', 'POST', '/api/pilot/invites',
             '/api/pilot/invites', 'json'),
            ('invites-resend', 'POST',
             f'/api/pilot/invites/{self.invite_id}/resend',
             '/api/pilot/invites/{invite_id}/resend', 'json'),
            ('invites-revoke', 'POST',
             f'/api/pilot/invites/{self.invite_id}/revoke',
             '/api/pilot/invites/{invite_id}/revoke', 'json'),
            ('reset-request', 'POST', '/api/pilot/password-resets',
             '/api/pilot/password-resets', 'json'),
            ('reset-consume', 'POST', '/api/pilot/password-resets/consume',
             '/api/pilot/password-resets/consume', 'json'),
            ('feedback-create', 'POST', '/api/pilot/feedback',
             '/api/pilot/feedback', 'json'),
            ('feedback-status', 'POST', '/api/pilot/feedback/status',
             '/api/pilot/feedback/status', 'json'),
            ('readings-create', 'POST', '/api/pilot/readings',
             '/api/pilot/readings', 'json'),
            ('delete-readings', 'DELETE',
             f'/api/pilot/sites/{SITE_A}/readings',
             '/api/pilot/sites/{site_id}/readings', 'delete'),
            ('csv-import', 'POST', '/api/pilot/readings/import',
             '/api/pilot/readings/import', 'csv'),
        ]

    def assert_state_intact(self):
        self.assertEqual(self.snapshot(), self.baseline)
        self.assertEqual(
            self.service.pilot_store.get_reading(
                self.reading_id)['tenant_id'], self.tenant)
        feedback = self.service.feedback_store.get_feedback(
            self.tenant, self.feedback_id)
        self.assertEqual(feedback['status'], 'new')
        invite = self.service.pilot_invites.get_invite(
            self.alias, self.invite_id)
        self.assertEqual((invite['status'], invite['resend_count'],
                          invite['revision']), ('active', 0, 1))
        self.assertEqual(
            self.service.pilot_invites.verify_invite(
                self.invite_token)['invite_id'], self.invite_id)
        reset = self.service.pilot_password_resets.get_reset(
            self.alias, self.reset_id)
        self.assertEqual(reset['status'], 'active')
        self.assertEqual(
            self.service.pilot_password_resets.verify_reset(
                self.reset_token)['reset_id'], self.reset_id)
        status, payload, _headers, _body = self.raw_request(
            'GET', '/api/pilot/session')
        self.assertEqual(status, 200)
        self.assertEqual(payload['principal']['tenant_id'], self.tenant)

    def test_malformed_and_non_object_json_rejected_without_mutation(self):
        deep_json = ('[' * 10000 + ']' * 10000).encode('utf-8')
        oversized = b'{"pad":"' + (b'x' * MAX_BODY) + b'"}'
        self.assertGreater(len(oversized), MAX_BODY)
        bodies = [
            b'{',
            b'{"role":"member","role":"admin"}',
            b'{"x":NaN}',
            b'{"x":Infinity}',
            b'\xff\xfe',
            deep_json,
            oversized,
            b'[]',
            b'null',
            b'123',
            b'"' + SECRET_MARKER.encode('utf-8') + b'"',
        ]
        output = io.StringIO()
        with redirect_stderr(output):
            for name, method, path, _route_template, kind in self.routes():
                if kind == 'csv':
                    continue
                expected_error = (
                    DELETE_INVALID if kind == 'delete' else PILOT_BAD_JSON)
                for raw in bodies:
                    with self.subTest(route=name, size=len(raw)):
                        response = self.raw_request(
                            method, path, raw=raw,
                            headers={'Content-Type': 'application/json'})
                        self.assert_rejection(response, 400, expected_error)
        expected_logs = 9 * len(bodies)
        logged = self.assert_logs_clean(output.getvalue(), {
            '/api/pilot/invites',
            '/api/pilot/invites/{invite_id}/resend',
            '/api/pilot/invites/{invite_id}/revoke',
            '/api/pilot/password-resets',
            '/api/pilot/password-resets/consume',
            '/api/pilot/feedback', '/api/pilot/feedback/status',
            '/api/pilot/readings', '/api/pilot/sites/{site_id}/readings',
        })
        self.assertEqual(logged, expected_logs)
        self.assert_state_intact()

    def test_wrong_content_types_and_missing_headers_rejected_without_mutation(self):
        output = io.StringIO()
        log_count = 0
        with redirect_stderr(output):
            for name, method, path, _route_template, kind in self.routes():
                if kind == 'csv':
                    continue
                for headers in (
                    {},
                    {'Content-Type': 'text/plain'},
                    {'Content-Type': 'application/x-www-form-urlencoded'},
                ):
                    with self.subTest(route=name, headers=headers):
                        raw = json.dumps(
                            {'pad': SECRET_MARKER}).encode('utf-8')
                        response = self.raw_request(
                            method, path, raw=raw, headers=headers)
                        self.assert_rejection(
                            response, 400, BOUNDED_BODY,
                            secrets=(str(headers),))
                        log_count += 1
            # CSV import content-type contract is distinct and fixed.
            for headers in (
                {},
                {'Content-Type': 'text/plain'},
                {'Content-Type': 'application/json'},
            ):
                with self.subTest(route='csv-import', headers=headers):
                    response = self.raw_request(
                        'POST', '/api/pilot/readings/import',
                        raw=b'x', headers=headers)
                    self.assert_rejection(response, 400, CSV_BAD_TYPE)
                    log_count += 1
        logged = self.assert_logs_clean(output.getvalue(), {
            '/api/pilot/invites',
            '/api/pilot/invites/{invite_id}/resend',
            '/api/pilot/invites/{invite_id}/revoke',
            '/api/pilot/password-resets',
            '/api/pilot/password-resets/consume',
            '/api/pilot/feedback', '/api/pilot/feedback/status',
            '/api/pilot/readings', '/api/pilot/sites/{site_id}/readings',
            '/api/pilot/readings/import',
        })
        self.assertEqual(logged, log_count)
        self.assert_state_intact()

    def test_strict_extra_fields_overlong_and_wrong_types_rejected_without_mutation(self):
        output = io.StringIO()
        with redirect_stderr(output):
            # A448 invite/reset routes are strict about exact JSON fields.
            strict = (
                ('POST', '/api/pilot/invites',
                 {'role': 'member', 'unexpected': SECRET_MARKER},
                 'Unsupported fields are not accepted', 422),
                ('POST', '/api/pilot/invites',
                 {}, 'Unsupported fields are not accepted', 422),
                ('POST', '/api/pilot/invites',
                 {'role': 'x' * 300 + SECRET_MARKER},
                 'role must be one of: admin, member', 422),
                ('POST', '/api/pilot/invites',
                 {'role': 123}, 'role must be one of: admin, member', 422),
                ('POST', f'/api/pilot/invites/{self.invite_id}/resend',
                 {'unexpected': SECRET_MARKER},
                 'Unsupported fields are not accepted', 422),
                ('POST', f'/api/pilot/invites/{self.invite_id}/revoke',
                 {'unexpected': SECRET_MARKER},
                 'Unsupported fields are not accepted', 422),
                ('POST', '/api/pilot/password-resets',
                 {'account_label': ACCOUNT_LABEL,
                  'unexpected': SECRET_MARKER},
                 'Unsupported fields are not accepted', 422),
                ('POST', '/api/pilot/password-resets',
                 {'account_label': 'x' * 160 + SECRET_MARKER},
                 'account_label must be at most 160 characters', 422),
                ('POST', '/api/pilot/password-resets',
                 {'account_label': 'password=' + SECRET_MARKER},
                 'account_label must not contain secret or personal data', 422),
                ('POST', '/api/pilot/password-resets',
                 {'account_label': 123}, 'account_label is required', 422),
                ('POST', '/api/pilot/password-resets/consume',
                 {'reset_token': self.reset_token,
                  'unexpected': SECRET_MARKER},
                 'Unsupported fields are not accepted', 422),
                ('POST', '/api/pilot/password-resets/consume',
                 {'reset_token': 'x' * 300 + SECRET_MARKER},
                 'Invalid or expired reset token', 401),
                ('POST', '/api/pilot/password-resets/consume',
                 {'reset_token': 123},
                 'Invalid or expired reset token', 401),
            )
            for method, path, body, error, status in strict:
                with self.subTest(path=path, error=error, status=status):
                    response = self.raw_request(
                        method, path, raw=json.dumps(body).encode('utf-8'),
                        headers={'Content-Type': 'application/json'})
                    self.assert_rejection(response, status, error)

            # Overlong invite id path value is fixed 422 with no echo.
            overlong_invite = 'inv_' + ('a' * 300)
            response = self.raw_request(
                'POST', f'/api/pilot/invites/{overlong_invite}/resend',
                raw=b'{}', headers={'Content-Type': 'application/json'})
            self.assert_rejection(
                response, 422, 'invite_id is invalid',
                secrets=(overlong_invite,))

            # Feedback overlong/non-string fields: 422 validation envelope,
            # fixed messages, no submitted text echoed, no row created.
            feedback_cases = (
                {'category': 'bug',
                 'message': SECRET_MARKER + ('x' * 4001)},
                {'category': 'bug', 'message': 'ok', 'title': 'x' * 201},
                {'category': 'unknown', 'message': 'ok'},
                {'category': ['bug'], 'message': 'ok'},
                {'category': 'bug', 'message': ['x']},
                {'category': 'bug', 'message': 'ok', 'title': {'x': 1}},
            )
            for body in feedback_cases:
                with self.subTest(route='feedback-create', body=str(body)[:40]):
                    response = self.raw_request(
                        'POST', '/api/pilot/feedback',
                        raw=json.dumps(body).encode('utf-8'),
                        headers={'Content-Type': 'application/json'})
                    self.assert_rejection(
                        response, 422, 'Feedback validation failed',
                        expected_keys=('error', 'errors', 'request_id'))

            # Feedback status overlong/wrong-type fields: fixed 422, no status
            # change, no submitted marker echoed.
            status_cases = (
                {'feedback_id': 'x' * 200 + SECRET_MARKER,
                 'status': 'triaged'},
                {'feedback_id': self.feedback_id, 'status': 'x' * 300},
                {'feedback_id': ['x'], 'status': 'triaged'},
                {'feedback_id': self.feedback_id, 'status': ['triaged']},
                {'feedback_id': self.feedback_id, 'status': 'unknown'},
            )
            for body in status_cases:
                with self.subTest(route='feedback-status', body=str(body)[:40]):
                    response = self.raw_request(
                        'POST', '/api/pilot/feedback/status',
                        raw=json.dumps(body).encode('utf-8'),
                        headers={'Content-Type': 'application/json'})
                    self.assert_rejection(
                        response, 422, 'Feedback validation failed',
                        expected_keys=('error', 'errors', 'request_id'))

            # Manual reading overlong/wrong-type fields: fixed 422, no row.
            valid_reading = {
                'site_id': SITE_A, 'measured_at': self.measured_at,
                'tank_capacity_l': 500000, 'fuel_level_l': 185000,
                'burn_lph': 4200, 'reserve_l': 50000,
            }
            reading_cases = (
                dict(valid_reading, site_id=('x' * 129) + SECRET_MARKER),
                dict(valid_reading, site_id={'bad': 1}),
                dict(valid_reading, fuel_level_l=['bad']),
                dict(valid_reading, burn_lph=True),
                dict(valid_reading, reserve_l={'bad': 1}),
                dict(valid_reading, measured_at='x' * 200),
            )
            for body in reading_cases:
                with self.subTest(route='reading-create', body=str(body)[:40]):
                    response = self.raw_request(
                        'POST', '/api/pilot/readings',
                        raw=json.dumps(body).encode('utf-8'),
                        headers={'Content-Type': 'application/json'})
                    self.assert_rejection(
                        response, 422, 'Reading validation failed',
                        expected_keys=('error', 'errors', 'request_id'))
            raw_inf = (
                '{"site_id":"%s","measured_at":"%s","tank_capacity_l":'
                '1e400,"fuel_level_l":185000,"burn_lph":4200,'
                '"reserve_l":50000}' % (SITE_A, self.measured_at)
            ).encode('utf-8')
            response = self.raw_request(
                'POST', '/api/pilot/readings', raw=raw_inf,
                headers={'Content-Type': 'application/json'})
            self.assert_rejection(
                response, 422, 'Reading validation failed',
                expected_keys=('error', 'errors', 'request_id'))

            # DELETE overlong confirm field: fixed 422 envelope, no deletion.
            response = self.raw_request(
                'DELETE', f'/api/pilot/sites/{SITE_A}/readings',
                raw=json.dumps(
                    {'confirm': 'x' * 200 + SECRET_MARKER}).encode('utf-8'),
                headers={'Content-Type': 'application/json'})
            self.assert_rejection(
                response, 422, 'Deletion confirmation required',
                expected_keys=('error', 'detail', 'request_id'))
        allowed_routes = {
            '/api/pilot/invites',
            '/api/pilot/invites/{invite_id}/resend',
            '/api/pilot/invites/{invite_id}/revoke',
            '/api/pilot/password-resets',
            '/api/pilot/password-resets/consume',
            '/api/pilot/feedback', '/api/pilot/feedback/status',
            '/api/pilot/readings',
            '/api/pilot/sites/{site_id}/readings',
        }
        self.assertGreater(
            self.assert_logs_clean(output.getvalue(), allowed_routes), 0)
        self.assert_state_intact()

    def test_csv_import_malformed_oversized_and_bad_content_types_no_mutation(self):
        header = ','.join(fuel_ingestion.TEMPLATE_HEADER)
        valid_row = (
            f'{SITE_A},{self.measured_at},500000,185000,4200,50000,,,'
        )
        valid_csv = (header + '\n' + valid_row + '\n').encode('utf-8')
        output = io.StringIO()
        with redirect_stderr(output):
            for headers in (
                {},
                {'Content-Type': 'text/plain'},
                {'Content-Type': 'application/json'},
            ):
                response = self.raw_request(
                    'POST', '/api/pilot/readings/import',
                    raw=valid_csv, headers=headers)
                self.assert_rejection(response, 400, CSV_BAD_TYPE)

            response = self.raw_request(
                'POST', '/api/pilot/readings/import', raw=b'',
                headers={'Content-Type': 'text/csv'})
            self.assert_rejection(response, 400, CSV_BAD_SIZE)

            oversized_csv = b'x' * (MAX_CSV_BODY + 1)
            self.assertGreater(len(oversized_csv), MAX_CSV_BODY)
            response = self.raw_request(
                'POST', '/api/pilot/readings/import',
                raw=oversized_csv, headers={'Content-Type': 'text/csv'})
            self.assert_rejection(response, 400, CSV_BAD_SIZE)

            response = self.raw_request(
                'POST', '/api/pilot/readings/import', raw=b'\xff\xfe',
                headers={'Content-Type': 'text/csv'})
            self.assert_rejection(response, 400, CSV_BAD_UTF8)

            malformed_csv = b'"' + SECRET_MARKER.encode('utf-8')
            response = self.raw_request(
                'POST', '/api/pilot/readings/import', raw=malformed_csv,
                headers={'Content-Type': 'text/csv'})
            self.assert_rejection(
                response, 422, CSV_ROW_ERROR,
                expected_keys=(
                    'error', 'row_errors', 'imported', 'request_id'))

            # Overlong site id in a CSV row: 422 row error fixed, no rows.
            overlong_site = ('x' * 129) + SECRET_MARKER
            overlong_csv = (
                header + '\n'
                + f'{overlong_site},{self.measured_at},500000,185000,'
                  '4200,50000,,,\n'
            ).encode('utf-8')
            response = self.raw_request(
                'POST', '/api/pilot/readings/import', raw=overlong_csv,
                headers={'Content-Type': 'text/csv'})
            self.assert_rejection(
                response, 422, CSV_ROW_ERROR,
                expected_keys=(
                    'error', 'row_errors', 'imported', 'request_id'))

            unknown_header = (
                header + ',unexpected\n' + valid_row + ',x\n'
            ).encode('utf-8')
            response = self.raw_request(
                'POST', '/api/pilot/readings/import', raw=unknown_header,
                headers={'Content-Type': 'text/csv'})
            self.assert_rejection(
                response, 422, CSV_ROW_ERROR,
                expected_keys=(
                    'error', 'row_errors', 'imported', 'request_id'))
        allowed_routes = {
            '/api/pilot/readings/import',
            '/api/pilot/readings',
        }
        self.assertGreater(
            self.assert_logs_clean(output.getvalue(), allowed_routes), 0)
        self.assert_state_intact()

    def test_deep_nested_json_delete_gap_fixed_returns_400_no_traceback(self):
        deep_json = ('[' * 10000 + ']' * 10000).encode('utf-8')
        self.assertLess(len(deep_json), MAX_BODY)
        output = io.StringIO()
        with redirect_stderr(output):
            response = self.raw_request(
                'DELETE', f'/api/pilot/sites/{SITE_A}/readings',
                raw=deep_json,
                headers={'Content-Type': 'application/json'})
            self.assert_rejection(response, 400, DELETE_INVALID)
        logs = output.getvalue()
        self.assertNotIn('Traceback', logs)
        self.assertNotIn('Exception occurred', logs)
        self.assertNotIn('RecursionError', logs)
        lines = [line for line in logs.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual(set(record), {
            'request_id', 'route', 'status', 'error_class'})
        self.assertEqual(record['route'],
                         '/api/pilot/sites/{site_id}/readings')
        self.assertEqual(record['status'], 400)
        self.assertEqual(record['error_class'], 'BadRequest')
        self.assert_state_intact()


if __name__ == '__main__':
    unittest.main()

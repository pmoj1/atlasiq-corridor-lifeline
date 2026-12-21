"""A309 focused synthetic tests: pilot API credential-rotation + error-envelope wiring.

Loopback HTTP + disposable temp SQLite only; no real credentials, customer
data, network/provider calls or frontend changes. Proves A301 forced rotation
is enforced on the pilot login route (no session for flagged users, safe
rotation outcome, tenant isolation preserved) and A302 request-id/error-
envelope helpers are wired into mining_server pilot error responses while the
existing legacy default error shape remains backward compatible.
"""
from contextlib import redirect_stderr
import io
import json
import re
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from http.server import ThreadingHTTPServer

from corridor_lifeline import pilot_credential_rotation, pilot_error_envelope
from corridor_lifeline.mining_server import (
    PILOT_ERROR_ENVELOPE_HEADER, PILOT_ERROR_ENVELOPE_MODE,
    MiningService, PilotCredentialRotationRequired,
)

TOKEN = 'a' * 32
EMAIL_A = 'synthetic.a309.alpha@example.invalid'
EMAIL_B = 'synthetic.a309.beta@example.invalid'
OLD_A = 'synthetic-a309-alpha-old-credential-9f3a'
NEW_A = 'synthetic-a309-alpha-new-credential-8e2b!'
WRONG_A = 'synthetic-a309-alpha-wrong-credential-7d1c'
PASSWORD_B = 'synthetic-a309-beta-credential-6c0d'
ALL_SECRETS = (OLD_A, NEW_A, WRONG_A, PASSWORD_B, TOKEN)
HEX32 = re.compile(r'^[0-9a-f]{32}$')
ENVELOPE_KEYS = {'error_code', 'message', 'request_id', 'status'}
ENVELOPE_HEADERS = {PILOT_ERROR_ENVELOPE_HEADER: PILOT_ERROR_ENVELOPE_MODE}


class PilotIntegrationA309Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant_a = self.service.auth.create_tenant('Synthetic A309 Tenant A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A309 Tenant B')
        self.user_a = self.service.auth.create_user(
            self.tenant_a, EMAIL_A, OLD_A, 'admin')
        self.user_b = self.service.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD_B, 'member')

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, method, path, *, body=None, cookie=None, headers=None):
        request_headers = {
            'Origin': self.base,
            'X-AtlasIQ-Token': self.service.csrf,
        }
        if cookie:
            request_headers['Cookie'] = cookie
        data = None
        if body is not None:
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
        raw = response.read()
        content_type = response.headers.get('Content-Type') or ''
        if 'json' in content_type and raw:
            payload = json.loads(raw.decode('utf-8'))
        else:
            payload = raw
        return response.status, payload, response.headers

    def login(self, email, password, *, headers=None):
        return self.request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password},
            cookie='', headers=headers)

    @staticmethod
    def reading_body(site_id='site-a309'):
        return {
            'site_id': site_id,
            'measured_at': '2024-01-01T06:00:00+00:00',
            'tank_capacity_l': 500000,
            'fuel_level_l': 185000,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }

    def cookie_from(self, headers):
        return headers['Set-Cookie'].split(';', 1)[0]

    def assert_no_secrets(self, value):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        for secret in ALL_SECRETS:
            self.assertNotIn(secret, text)

    def assert_envelope(self, payload, headers, *, status, error_code, message):
        self.assertEqual(set(payload), ENVELOPE_KEYS)
        self.assertEqual(payload['status'], status)
        self.assertEqual(payload['error_code'], error_code)
        self.assertEqual(payload['message'], message)
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        self.assert_no_secrets(payload)


class CredentialRotationWiringTests(PilotIntegrationA309Case):
    def test_first_login_is_blocked_until_forced_rotation_then_tenant_isolated(self):
        flagged = self.service.credential_rotation.flag_provisioned_credential(
            self.tenant_a, self.user_a)
        self.assertTrue(flagged['must_rotate'])
        self.assertTrue(self.service.credential_rotation.is_rotation_required(
            self.tenant_a, self.user_a))
        self.assertIsNone(self.service.credential_rotation.rotation_status(
            self.tenant_b, self.user_a))

        # Flagged valid credential is blocked on the real login route with no
        # session/cookie; response is the safe A302 structured envelope.
        err = io.StringIO()
        with redirect_stderr(err):
            status, pending, headers = self.login(EMAIL_A, OLD_A)
        self.assertEqual(status, 403, pending)
        self.assert_envelope(
            pending, headers, status=403, error_code='forbidden',
            message='Not authorised.')
        self.assertNotIn('Set-Cookie', headers)
        self.assert_no_secrets(err.getvalue())
        self.assertNotIn(EMAIL_A, json.dumps(pending))
        with self.service.auth._db as db:
            active = db.execute(
                'SELECT COUNT(*) FROM sessions WHERE user_id=? AND revoked=0',
                (self.user_a,)).fetchone()[0]
        self.assertEqual(active, 0)
        self.assertTrue(self.service.credential_rotation.is_rotation_required(
            self.tenant_a, self.user_a))

        # Direct service login also raises the safe no-token exception.
        with self.assertRaises(PilotCredentialRotationRequired) as raised:
            self.service.pilot_login(EMAIL_A, OLD_A)
        self.assertIsNone(getattr(raised.exception, 'token', None))
        self.assert_no_secrets(str(raised.exception))
        self.assertEqual(raised.exception.rotation_required, True)
        self.assertEqual(raised.exception.tenant_id, self.tenant_a)
        self.assertEqual(raised.exception.user_id, self.user_a)
        self.assert_no_secrets(repr(raised.exception.__dict__))

        # Wrong credential on a flagged account remains a generic 401 legacy
        # error (does not disclose rotation state or leak credentials).
        status, wrong, headers = self.login(EMAIL_A, WRONG_A)
        self.assertEqual(status, 401)
        self.assertEqual(set(wrong), {'error', 'request_id'})
        self.assertEqual(wrong['error'], 'Invalid email or password')
        self.assertNotIn('Set-Cookie', headers)
        self.assert_no_secrets(wrong)

        # Tenant B is unaffected by tenant A's flagged state and can use the
        # pilot API; its session/data never expose tenant A.
        status, login_b, headers_b = self.login(EMAIL_B, PASSWORD_B)
        self.assertEqual(status, 200, login_b)
        cookie_b = self.cookie_from(headers_b)
        self.assertEqual(login_b['principal']['tenant_id'], self.tenant_b)
        status, created_b, _ = self.request(
            'POST', '/api/pilot/readings', body=self.reading_body('site-b309'),
            cookie=cookie_b)
        self.assertEqual(status, 201, created_b)
        self.assertEqual(created_b['reading']['tenant_id'], self.tenant_b)
        status, b_readings, _ = self.request(
            'GET', '/api/pilot/readings', cookie=cookie_b)
        self.assertEqual(status, 200)
        self.assertEqual([item['tenant_id'] for item in b_readings['items']],
                         [self.tenant_b])

        # Wrong-tenant rotation is refused without changing A's flag.
        with self.assertRaises(pilot_credential_rotation.CredentialRotationError) as bad_scope:
            self.service.pilot_rotate_credential(
                self.tenant_b, EMAIL_A, OLD_A, NEW_A)
        self.assert_no_secrets(str(bad_scope.exception))
        self.assertTrue(self.service.credential_rotation.is_rotation_required(
            self.tenant_a, self.user_a))
        self.assertIsNone(self.service.credential_rotation.rotation_status(
            self.tenant_b, self.user_a))

        # Correct tenant rotation clears the flag, revokes sessions, and
        # returns no credential/hash/token material; old credential is dead.
        with redirect_stderr(io.StringIO()) as out:
            rotated = self.service.pilot_rotate_credential(
                self.tenant_a, EMAIL_A, OLD_A, NEW_A)
        self.assertEqual(out.getvalue(), '')
        self.assertEqual(rotated['status'], 'rotated')
        self.assertEqual(rotated['tenant_id'], self.tenant_a)
        self.assertEqual(rotated['user_id'], self.user_a)
        self.assertFalse(rotated['rotation_required'])
        self.assert_no_secrets(rotated)
        self.assertFalse(self.service.credential_rotation.is_rotation_required(
            self.tenant_a, self.user_a))
        status, old_login, headers = self.login(EMAIL_A, OLD_A)
        self.assertEqual(status, 401)
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(set(old_login), {'error', 'request_id'})
        status, login_a, headers_a = self.login(EMAIL_A, NEW_A)
        self.assertEqual(status, 200, login_a)
        self.assertEqual(login_a['status'], 'authenticated')
        self.assertEqual(login_a['principal']['tenant_id'], self.tenant_a)
        self.assertEqual(login_a['principal']['user_id'], self.user_a)
        self.assertNotIn(NEW_A, json.dumps(login_a))
        cookie_a = self.cookie_from(headers_a)
        self.assertIn('atlasiq_pilot_session=', headers_a['Set-Cookie'])

        # New A session sees only A's data, never B's row; B's session stays
        # valid across A's rotation and audit rows remain tenant scoped.
        status, a_readings, _ = self.request(
            'GET', '/api/pilot/readings', cookie=cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(a_readings['count'], 0)
        status, session_b, _ = self.request(
            'GET', '/api/pilot/session', cookie=cookie_b)
        self.assertEqual(status, 200)
        self.assertEqual(session_b['principal']['tenant_id'], self.tenant_b)
        status, a_session, _ = self.request(
            'GET', '/api/pilot/session', cookie=cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(a_session['principal']['tenant_id'], self.tenant_a)
        audit_a = self.service.tenant_audit.query(self.tenant_a)
        audit_b = self.service.tenant_audit.query(self.tenant_b)
        self.assertTrue(audit_a)
        self.assertTrue(all(row['tenant_id'] == self.tenant_a for row in audit_a))
        self.assertTrue(all(row['tenant_id'] == self.tenant_b for row in audit_b))
        self.assertNotIn(self.tenant_b, json.dumps(audit_a))
        self.assertNotIn(self.tenant_a, json.dumps(audit_b))
        self.assertTrue(self.service.auth.verify_audit_chain()['ok'])

    def test_rotation_state_persists_across_service_reopen(self):
        self.service.credential_rotation.flag_provisioned_credential(
            self.tenant_a, self.user_a)
        # Close/reopen through the real MiningService; the flag in auth.sqlite3
        # remains enforced (no session) and rotation still requires current
        # credential proof.
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        status, pending, headers = self.login(EMAIL_A, OLD_A)
        self.assertEqual(status, 403, pending)
        self.assertEqual(set(pending), ENVELOPE_KEYS)
        self.assertNotIn('Set-Cookie', headers)
        self.assertTrue(self.service.credential_rotation.is_rotation_required(
            self.tenant_a, self.user_a))
        self.assert_no_secrets(pending)


class StructuredErrorEnvelopeWiringTests(PilotIntegrationA309Case):
    def test_pilot_error_responses_opt_in_request_id_and_structured_envelope(self):
        client_id = 'synthetic-a309-client-id.01'
        headers_opt_in = dict(ENVELOPE_HEADERS, **{'X-Request-ID': client_id})

        # 401 authentication error on a pilot route -> four-field A302 envelope.
        status, payload, headers = self.request(
            'GET', '/api/pilot/session', cookie='', headers=headers_opt_in)
        self.assertEqual(status, 401, payload)
        self.assert_envelope(
            payload, headers, status=401, error_code='authentication_required',
            message='Authentication required.')
        self.assertEqual(headers['X-Request-ID'], client_id)
        self.assertEqual(payload['request_id'], client_id)

        # Invalid login error uses the same opt-in envelope, no cookie/secret.
        err = io.StringIO()
        with redirect_stderr(err):
            status, payload, headers = self.login(
                EMAIL_A, WRONG_A, headers=headers_opt_in)
        self.assertEqual(status, 401, payload)
        self.assert_envelope(
            payload, headers, status=401, error_code='authentication_required',
            message='Authentication required.')
        self.assertEqual(payload['request_id'], client_id)
        self.assertNotIn('Set-Cookie', headers)
        self.assert_no_secrets(err.getvalue())
        self.assertNotIn(WRONG_A, json.dumps(payload))

        # Authenticated validation error -> validation_error 422 envelope.
        status, login_a, headers_a = self.login(EMAIL_B, PASSWORD_B)
        self.assertEqual(status, 200, login_a)
        cookie_b = self.cookie_from(headers_a)
        marker = 'SYNTHETIC-A309-VALIDATION-MARKER-5b1e'
        status, payload, headers = self.request(
            'POST', '/api/pilot/readings',
            body=self.reading_body(site_id=marker) | {'fuel_level_l': -99},
            cookie=cookie_b, headers=headers_opt_in)
        self.assertEqual(status, 422, payload)
        self.assert_envelope(
            payload, headers, status=422, error_code='validation_error',
            message='Request validation failed.')
        self.assertNotIn(marker, json.dumps(payload))
        self.assertEqual(headers['X-Request-ID'], client_id)

        # Missing/foreign-looking path -> not_found 404 envelope, no marker echo.
        status, payload, headers = self.request(
            'GET', '/api/pilot/readings/rd_missing_a309_5b1e',
            cookie=cookie_b, headers=headers_opt_in)
        self.assertEqual(status, 404, payload)
        self.assert_envelope(
            payload, headers, status=404, error_code='not_found',
            message='Resource not found.')
        self.assertNotIn('rd_missing_a309_5b1e', json.dumps(payload))

        # Unsafe/oversized client request id is replaced with 32-hex and matches
        # both header and envelope body; no unsafe marker echoed.
        unsafe_id = 'x' * 129
        status, payload, headers = self.request(
            'GET', '/api/pilot/session', cookie='',
            headers={PILOT_ERROR_ENVELOPE_HEADER: PILOT_ERROR_ENVELOPE_MODE,
                     'X-Request-ID': unsafe_id})
        self.assertEqual(status, 401)
        self.assert_envelope(
            payload, headers, status=401, error_code='authentication_required',
            message='Authentication required.')
        self.assertRegex(headers['X-Request-ID'], HEX32)
        self.assertRegex(payload['request_id'], HEX32)
        self.assertNotEqual(payload['request_id'], unsafe_id)

        # Default (no opt-in header) legacy pilot error shape stays unchanged,
        # while safe client request-id resolution is still wired in.
        status, legacy, headers = self.login(
            EMAIL_A, WRONG_A, headers={'X-Request-ID': client_id})
        self.assertEqual(status, 401)
        self.assertEqual(set(legacy), {'error', 'request_id'})
        self.assertEqual(legacy['error'], 'Invalid email or password')
        self.assertEqual(legacy['request_id'], client_id)
        self.assertEqual(headers['X-Request-ID'], client_id)
        self.assertNotIn('Set-Cookie', headers)
        status, generated, headers = self.login(EMAIL_A, WRONG_A)
        self.assertEqual(set(generated), {'error', 'request_id'})
        self.assertRegex(generated['request_id'], HEX32)
        self.assertEqual(generated['request_id'], headers['X-Request-ID'])

        # Wrong opt-in value stays legacy; non-pilot route is not enveloped
        # even when the header is present (pilot routes only).
        status, legacy_wrong, headers = self.request(
            'GET', '/api/pilot/session', cookie='',
            headers={PILOT_ERROR_ENVELOPE_HEADER: 'legacy'})
        self.assertEqual(status, 401)
        self.assertEqual(set(legacy_wrong), {'error', 'request_id'})
        status, non_pilot, headers = self.request(
            'GET', '/api/mining/history', cookie='', headers=headers_opt_in)
        self.assertEqual(status, 401)
        self.assertEqual(set(non_pilot), {'error', 'request_id'})
        self.assertEqual(non_pilot['request_id'], client_id)

    def test_structured_error_logs_keep_safe_shape_and_rotation_no_leak(self):
        client_id = 'synthetic-a309-log-client'
        err = io.StringIO()
        with redirect_stderr(err):
            status, payload, headers = self.request(
                'GET', '/api/pilot/session', cookie='',
                headers=dict(ENVELOPE_HEADERS, **{'X-Request-ID': client_id}))
            self.assertEqual(status, 401)
            self.assert_envelope(
                payload, headers, status=401,
                error_code='authentication_required',
                message='Authentication required.')
            self.service.credential_rotation.flag_provisioned_credential(
                self.tenant_a, self.user_a)
            status, pending, pending_headers = self.login(EMAIL_A, OLD_A)
            self.assertEqual(status, 403)
            self.assertEqual(set(pending), ENVELOPE_KEYS)
            self.assertNotIn('Set-Cookie', pending_headers)
        records = [json.loads(line) for line in err.getvalue().splitlines()
                   if line.strip()]
        self.assertGreaterEqual(len(records), 2)
        for record in records:
            self.assertEqual(
                set(record), {'request_id', 'route', 'status', 'error_class'})
            if record['request_id'] != client_id:
                self.assertRegex(record['request_id'], HEX32)
        self.assertEqual(records[0]['request_id'], client_id)
        self.assertEqual(records[0]['route'], '/api/pilot/session')
        self.assertEqual(records[0]['status'], 401)
        self.assert_no_secrets(err.getvalue())
        self.assertNotIn(EMAIL_A, err.getvalue())
        self.assertNotIn('CredentialRotationRequired', json.dumps(pending))
        self.assertTrue(all(
            row['request_id'] != OLD_A for row in records))
        # Envelope helper outputs match the module's strict four-field shape.
        unit = pilot_error_envelope.build_error_envelope(
            category='forbidden', request_id=client_id)
        self.assertEqual(set(unit), ENVELOPE_KEYS)
        self.assertEqual(unit['status'], 403)

    def test_forged_scope_and_missing_cookie_errors_are_generic_envelope_safe(self):
        # Tenant A cannot use a forged tenant scope or unsafe marker; exact
        # legacy default and opt-in envelope both avoid leaks.
        status, login_a, headers_a = self.login(EMAIL_A, OLD_A)
        self.assertEqual(status, 200, login_a)
        cookie_a = self.cookie_from(headers_a)
        marker = 'SYNTHETIC-A309-FORGED-TENANT-MARKER'
        status, forged, headers = self.request(
            'GET', f'/api/pilot/readings?tenant_id={marker}',
            cookie=cookie_a, headers=ENVELOPE_HEADERS)
        self.assertEqual(status, 200, forged)
        self.assertEqual(forged['count'], 0)
        self.assertNotIn(marker, json.dumps(forged))
        status, payload, headers = self.request(
            'GET', '/api/pilot/session', cookie='',
            headers=ENVELOPE_HEADERS)
        self.assertEqual(status, 401)
        self.assert_envelope(
            payload, headers, status=401, error_code='authentication_required',
            message='Authentication required.')
        status, legacy, _ = self.request(
            'GET', '/api/pilot/session', cookie='')
        self.assertEqual(status, 401)
        self.assertEqual(set(legacy), {'error', 'request_id'})
        self.assertEqual(legacy['error'], 'Sign in with a pilot account to continue.')

    def test_rotation_blocks_old_session_and_time_patched_lockout_still_works(self):
        # Existing auth clock patch seam is preserved by sharing the service
        # TenantAuthStore connection with the rotation store.
        for _ in range(5):
            self.login(EMAIL_A, WRONG_A)
        original_now = self.service.auth._now
        with patch.object(self.service.auth, '_now',
                          return_value=original_now() + 901):
            status, login_a, headers = self.login(EMAIL_A, OLD_A)
            self.assertEqual(status, 200, login_a)
            self.assertIn('Set-Cookie', headers)
            self.service.pilot_logout(self.cookie_from(headers))
        # Flagging now blocks subsequent login and revokes the freshly issued
        # session without returning a usable cookie.
        self.service.credential_rotation.flag_provisioned_credential(
            self.tenant_a, self.user_a)
        status, pending, headers = self.login(EMAIL_A, OLD_A)
        self.assertEqual(status, 403)
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(set(pending), ENVELOPE_KEYS)
        with self.service.auth._db as db:
            active = db.execute(
                'SELECT COUNT(*) FROM sessions WHERE user_id=? AND revoked=0',
                (self.user_a,)).fetchone()[0]
        self.assertEqual(active, 0)


if __name__ == '__main__':
    unittest.main()

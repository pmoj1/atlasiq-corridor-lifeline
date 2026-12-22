"""A498: pilot credential-rotation and password-policy gate proof.

Synthetic loopback + disposable private SQLite only; no real credentials,
accounts, customers, email sending, provider/network calls, deployment,
secrets, spend or frontend changes. Audited existing session-expiry/revocation,
login-throttling, password-reset and tenant-invite tests first and complements
them with one integrated credential-rotation/password-policy gate proof over
the shared service auth/pilot stores and HTTP routes.

Proves:
- password rotation/reset revokes only the target user's existing sessions,
  rejects the old password, accepts the new password, and leaves other users
  and other tenants untouched;
- weak/short/oversized new passwords are rejected with fixed secret-free
  errors while the old credential and existing sessions keep working;
- password-reset and invite tokens are single-use, expire at their fixed TTL
  boundaries, are stored hashed only, and raw token material never appears in
  shared SQLite rows/audit/file bytes, structured logs, or non-issuance HTTP
  responses;
- repeated failed logins after a rotation still trigger the existing
  account lockout, with generic HTTP errors and other users/tenants unaffected.
"""

from contextlib import redirect_stderr
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import hashlib
import io
import json
import re
import sqlite3
import tempfile
import threading
import unittest

from corridor_lifeline import pilot_credential_rotation, pilot_invites
from corridor_lifeline import pilot_password_resets
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.tenant_auth import AuthError

TOKEN = 'v' * 32
TENANT_A_NAME = 'Synthetic A498 Tenant Alpha'
TENANT_B_NAME = 'Synthetic A498 Tenant Bravo'
EMAIL_A1 = 'synthetic.a498.alpha.one@example.invalid'
EMAIL_A2 = 'synthetic.a498.alpha.two@example.invalid'
EMAIL_B1 = 'synthetic.a498.bravo.one@example.invalid'
PASSWORD_A1 = 'synthetic-a498-alpha1-old-password'
NEW_A1 = 'synthetic-a498-alpha1-new-password'
PASSWORD_A2 = 'synthetic-a498-alpha2-old-password'
NEW_A2 = 'synthetic-a498-alpha2-new-password'
PASSWORD_B1 = 'synthetic-a498-bravo1-password'
FIXED_INVALID = 'Invalid email or password'
FIXED_SESSION = 'Sign in with a pilot account to continue.'
FIXED_WEAK_RESET = (
    'Password must be 12 characters or more and at most 4096 bytes')
FIXED_WEAK_ROTATE = (
    'New credential must be 12 characters or more and at most 4096 bytes')
FIXED_RESET_TOKEN = 'Invalid or expired reset token'
FIXED_INVITE_TOKEN = 'Invalid or expired invite'
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')
LEAK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'DatabaseError',
    'RuntimeError',
)
RESET_TTL_SECONDS = 900
INVITE_TTL_SECONDS = 7 * 24 * 60 * 60


class PilotCredentialRotationGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(
            self.tmp.name, TOKEN, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.port = self.server.server_port
        self.base = f'http://127.0.0.1:{self.port}'

        self.tenant_a = self.service.auth.create_tenant(TENANT_A_NAME)
        self.tenant_b = self.service.auth.create_tenant(TENANT_B_NAME)
        self.user_a1 = self.service.auth.create_user(
            self.tenant_a, EMAIL_A1, PASSWORD_A1, 'admin')
        self.user_a2 = self.service.auth.create_user(
            self.tenant_a, EMAIL_A2, PASSWORD_A2, 'member')
        self.user_b1 = self.service.auth.create_user(
            self.tenant_b, EMAIL_B1, PASSWORD_B1, 'admin')
        self.alias_a = self.service._pilot_module_tenant_key(self.tenant_a)

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def request(self, method, path, *, body=None, cookie='', headers=None):
        merged = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie:
            merged['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            merged.setdefault('Content-Type', 'application/json')
        elif method in ('POST', 'DELETE'):
            data = b''
        merged.update(headers or {})
        connection = HTTPConnection('127.0.0.1', self.port, timeout=60)
        try:
            connection.request(method, path, body=data, headers=merged)
            response = connection.getresponse()
            raw = response.read()
            status = response.status
            response_headers = {
                key.lower(): value for key, value in response.getheaders()}
        finally:
            connection.close()
        ctype = response_headers.get('content-type', '')
        payload = (
            json.loads(raw.decode('utf-8'))
            if 'json' in ctype and raw else raw)
        return status, payload, response_headers, raw

    def login(self, email, password):
        status, payload, headers, raw = self.request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password}, cookie='')
        cookie = None
        if status == 200:
            cookie = headers['set-cookie'].split(';', 1)[0]
        return status, payload, headers, raw, cookie

    def assert_absent(self, value, secrets):
        text = (
            value.decode('utf-8', 'replace') if isinstance(value, bytes)
            else value if isinstance(value, str)
            else json.dumps(value, sort_keys=True, default=str))
        for secret in secrets:
            self.assertNotIn(str(secret), text)
        for marker in LEAK_MARKERS:
            self.assertNotIn(marker, text)

    def assert_http_error(self, response, status, message, secrets=()):
        code, payload, headers, raw = response
        self.assertEqual(code, status, payload)
        self.assertEqual(set(payload), {'error', 'request_id'}, payload)
        self.assertEqual(payload['error'], message)
        self.assertRegex(payload['request_id'], REQUEST_ID_RE)
        self.assertEqual(payload['request_id'], headers.get('x-request-id'))
        self.assertNotIn('set-cookie', headers)
        self.assert_absent(raw, secrets)
        return payload, headers

    def assert_session_cookie(self, cookie, tenant_id, user_id=None):
        status, payload, _headers, raw = self.request(
            'GET', '/api/pilot/session', cookie=cookie)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['principal']['tenant_id'], tenant_id)
        if user_id is not None:
            self.assertEqual(payload['principal']['user_id'], user_id)
        return payload

    def assert_no_password_material(self, text, passwords):
        self.assert_absent(text, passwords)
        self.assertNotIn('pbkdf2_sha256$', text)

    def assert_raw_token_not_stored(self, raw_token):
        raw_bytes = raw_token.encode('ascii')
        self.assertRegex(raw_token, r'^(?:ati|atpr)_[0-9a-f]{24}\.[A-Za-z0-9_-]{43}$')
        for file_name in ('pilot.sqlite3', 'auth.sqlite3'):
            path = self.service.data_dir / file_name
            self.assertNotIn(raw_bytes, path.read_bytes())
            connection = sqlite3.connect(str(path), timeout=2)
            try:
                tables = [
                    row[0] for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'")
                    if not row[0].startswith('sqlite_')]
                for table in tables:
                    rows = connection.execute(
                        f'SELECT * FROM "{table}"').fetchall()
                    self.assertNotIn(
                        raw_token,
                        json.dumps([list(row) for row in rows], default=str),
                        f'raw token found in table {table}')
            finally:
                connection.close()

    def test_rotation_revokes_only_target_sessions_and_other_tenant_survives(self):
        cookie_a1_second = self.login(EMAIL_A1, PASSWORD_A1)[4]
        cookie_a2 = self.login(EMAIL_A2, PASSWORD_A2)[4]
        cookie_b1 = self.login(EMAIL_B1, PASSWORD_B1)[4]
        status, payload, _headers, _raw, cookie_a1_first = self.login(
            EMAIL_A1, PASSWORD_A1)
        self.assertEqual(status, 200, payload)
        status, payload, _headers, _raw, extra_a1 = self.login(
            EMAIL_A1, PASSWORD_A1)
        self.assertEqual(status, 200, payload)
        a1_cookies = [cookie_a1_first, cookie_a1_second, extra_a1]
        for cookie in a1_cookies:
            self.assert_session_cookie(cookie, self.tenant_a, self.user_a1)
        self.assert_session_cookie(cookie_a2, self.tenant_a, self.user_a2)
        self.assert_session_cookie(cookie_b1, self.tenant_b, self.user_b1)

        flagged = self.service.credential_rotation.flag_must_rotate(
            self.tenant_a, self.user_a1)
        self.assertTrue(flagged['must_rotate'])
        # Wrong current credential does not rotate or revoke sessions.
        with self.assertRaises(
                pilot_credential_rotation.CredentialRotationError) as wrong:
            self.service.pilot_rotate_credential(
                self.tenant_a, EMAIL_A1, 'wrong-current-credential-498',
                NEW_A1)
        self.assertEqual(str(wrong.exception), 'Current credential is not valid')
        self.assert_absent(str(wrong.exception), (
            PASSWORD_A1, NEW_A1, 'wrong-current-credential-498'))
        for cookie in a1_cookies:
            self.assert_session_cookie(cookie, self.tenant_a, self.user_a1)

        rotated = self.service.pilot_rotate_credential(
            self.tenant_a, EMAIL_A1, PASSWORD_A1, NEW_A1)
        self.assertEqual(rotated['status'], 'rotated')
        self.assertIs(rotated['rotation_required'], False)
        self.assertEqual((rotated['tenant_id'], rotated['user_id'],
                          rotated['email']),
                         (self.tenant_a, self.user_a1, EMAIL_A1))
        self.assertGreaterEqual(rotated['sessions_revoked'], len(a1_cookies))
        self.assert_absent(json.dumps(rotated), (PASSWORD_A1, NEW_A1))
        self.assertFalse(
            self.service.credential_rotation.is_rotation_required(
                self.tenant_a, self.user_a1))
        # Password hash changed to PBKDF2 and never plaintext.
        with self.service.auth._db as db:
            password_hash = db.execute(
                'SELECT password_hash FROM users WHERE id=?',
                (self.user_a1,)).fetchone()[0]
            revoked_flags = db.execute(
                'SELECT revoked FROM sessions WHERE user_id=?',
                (self.user_a1,)).fetchall()
        self.assertTrue(password_hash.startswith('pbkdf2_sha256$'))
        self.assertNotIn(PASSWORD_A1, password_hash)
        self.assertNotIn(NEW_A1, password_hash)
        self.assertTrue(revoked_flags)
        self.assertTrue(all(row[0] == 1 for row in revoked_flags))

        # Old target sessions fail closed with fixed generic error; old
        # password no longer logs in; new password gets a fresh working session.
        output = io.StringIO()
        with redirect_stderr(output):
            for cookie in a1_cookies:
                self.assert_http_error(
                    self.request('GET', '/api/pilot/session', cookie=cookie),
                    401, FIXED_SESSION, (PASSWORD_A1, NEW_A1))
            self.assert_http_error(
                self.request('POST', '/api/pilot/login', body={
                    'email': EMAIL_A1, 'password': PASSWORD_A1}, cookie=''),
                401, FIXED_INVALID, (PASSWORD_A1, NEW_A1))
        self.assert_absent(output.getvalue(), (PASSWORD_A1, NEW_A1, TOKEN))
        status, login_payload, headers, raw, cookie_a1_new = self.login(
            EMAIL_A1, NEW_A1)
        self.assertEqual(status, 200, login_payload)
        self.assertEqual(login_payload['principal']['user_id'], self.user_a1)
        self.assertNotIn(NEW_A1, raw.decode('utf-8', 'replace'))
        self.assert_session_cookie(cookie_a1_new, self.tenant_a, self.user_a1)

        # Other same-tenant user and other-tenant user/session unaffected.
        self.assert_session_cookie(cookie_a2, self.tenant_a, self.user_a2)
        self.assert_session_cookie(cookie_b1, self.tenant_b, self.user_b1)
        self.assertEqual(self.login(EMAIL_A2, PASSWORD_A2)[0], 200)
        self.assertEqual(self.login(EMAIL_B1, PASSWORD_B1)[0], 200)
        # Cross-tenant attempts are generic and do not affect A1 or B1.
        with self.assertRaises(
                pilot_credential_rotation.CredentialRotationError) as cross:
            self.service.pilot_rotate_credential(
                self.tenant_b, EMAIL_A1, NEW_A1, 'synthetic-a498-other-tenant')
        self.assertEqual(str(cross.exception), 'User not found')
        with self.assertRaises(AuthError) as cross_reset:
            self.service.auth.reset_password(
                self.tenant_b, EMAIL_A1, 'synthetic-a498-other-reset')
        self.assertEqual(str(cross_reset.exception), 'User not found')
        self.assert_absent(str(cross.exception), (
            NEW_A1, PASSWORD_A1, 'synthetic-a498-other-tenant'))
        self.assert_absent(str(cross_reset.exception), (
            NEW_A1, PASSWORD_A1, 'synthetic-a498-other-reset'))
        self.assert_session_cookie(cookie_a1_new, self.tenant_a, self.user_a1)
        self.assert_session_cookie(cookie_b1, self.tenant_b, self.user_b1)
        self.assertEqual(self.login(EMAIL_B1, PASSWORD_B1)[0], 200)

    def test_weak_short_passwords_rejected_fixed_and_old_credential_survives(self):
        cookie_a2 = self.login(EMAIL_A2, PASSWORD_A2)[4]
        self.assert_session_cookie(cookie_a2, self.tenant_a, self.user_a2)
        bad_passwords = (
            '', 'short', 'x' * 11, 'x' * 4097, None, 123456789012,
        )
        for bad in bad_passwords:
            with self.subTest(bad_type=type(bad).__name__, length=(
                    len(bad) if isinstance(bad, str) else None)):
                with self.assertRaises(
                        pilot_credential_rotation.CredentialRotationError) as exc:
                    self.service.pilot_rotate_credential(
                        self.tenant_a, EMAIL_A2, PASSWORD_A2, bad)
                self.assertEqual(str(exc.exception), FIXED_WEAK_ROTATE)
                self.assertNotIn(PASSWORD_A2, str(exc.exception))
                if isinstance(bad, str) and bad:
                    self.assertNotIn(bad, str(exc.exception))
                with self.assertRaises(AuthError) as reset_exc:
                    self.service.auth.reset_password(
                        self.tenant_a, EMAIL_A2, bad)
                self.assertEqual(str(reset_exc.exception), FIXED_WEAK_RESET)
                self.assertNotIn(PASSWORD_A2, str(reset_exc.exception))
                with self.assertRaises(AuthError) as code_exc:
                    self.service.auth.confirm_password_reset_code(
                        EMAIL_A2, '000000', bad)
                self.assertEqual(str(code_exc.exception), FIXED_WEAK_RESET)
                self.assertNotIn(PASSWORD_A2, str(code_exc.exception))
        # Existing session and old credential still work; no rotation/audit
        # secret side effect occurred and no password appears in audit rows.
        self.assert_session_cookie(cookie_a2, self.tenant_a, self.user_a2)
        status, payload, headers, _raw, cookie_a2_new = self.login(
            EMAIL_A2, PASSWORD_A2)
        self.assertEqual(status, 200, payload)
        self.assert_session_cookie(cookie_a2_new, self.tenant_a, self.user_a2)
        self.assertIsNone(
            self.service.credential_rotation.rotation_status(
                self.tenant_a, self.user_a2))
        audit_text = json.dumps(
            self.service.auth.audit_for_tenant(self.tenant_a), default=str)
        self.assert_no_password_material(audit_text, (
            PASSWORD_A2, NEW_A2))
        # A strong password is accepted and then revokes the target sessions.
        rotated = self.service.pilot_rotate_credential(
            self.tenant_a, EMAIL_A2, PASSWORD_A2, NEW_A2)
        self.assertEqual(rotated['status'], 'rotated')
        self.assertGreaterEqual(rotated['sessions_revoked'], 1)
        self.assert_http_error(
            self.request('GET', '/api/pilot/session', cookie=cookie_a2),
            401, FIXED_SESSION, (PASSWORD_A2, NEW_A2))
        self.assertEqual(self.login(EMAIL_A2, PASSWORD_A2)[0], 401)
        self.assertEqual(self.login(EMAIL_A2, NEW_A2)[0], 200)

    def test_reset_and_invite_tokens_single_use_expire_hashed_no_raw_leak(self):
        admin_cookie = self.login(EMAIL_A1, PASSWORD_A1)[4]
        reset_clock = [1_800_000_000.0]
        invite_clock = [1_800_000_100.0]
        self.service.pilot_password_resets._now = lambda: reset_clock[0]
        self.service.pilot_invites._now = lambda: invite_clock[0]
        output = io.StringIO()
        with redirect_stderr(output):
            # ---- password-reset token lifecycle ----
            status, requested, _headers, _raw = self.request(
                'POST', '/api/pilot/password-resets',
                body={'account_label': 'Synthetic A498 Reset Account'},
                cookie=admin_cookie)
            self.assertEqual(status, 201, requested)
            raw_reset = requested['reset_token']
            reset_id = requested['reset']['reset_id']
            self.assertRegex(
                raw_reset, r'^atpr_[0-9a-f]{24}\.[A-Za-z0-9_-]{43}$')
            self.assertNotIn(raw_reset, json.dumps(requested['reset']))
            self.assertNotIn('token_hash', requested['reset'])
            self.assert_raw_token_not_stored(raw_reset)
            connection = sqlite3.connect(
                str(self.service.data_dir / 'pilot.sqlite3'), timeout=2)
            try:
                stored_hash = connection.execute(
                    'SELECT token_hash FROM pilot_password_resets'
                    ' WHERE reset_id=?', (reset_id,)).fetchone()[0]
            finally:
                connection.close()
            self.assertEqual(
                stored_hash,
                hashlib.sha256(raw_reset.encode('ascii')).hexdigest())
            self.assertNotIn(raw_reset, json.dumps(
                self.service.pilot_password_resets.list_events(
                    self.alias_a), default=str))
            self.assertNotIn(raw_reset, json.dumps(
                self.service.tenant_audit.query(self.tenant_a), default=str))

            status, consumed, _headers, raw = self.request(
                'POST', '/api/pilot/password-resets/consume',
                body={'reset_token': raw_reset}, cookie=admin_cookie)
            self.assertEqual(status, 200, consumed)
            self.assertEqual(consumed['reset']['reset_id'], reset_id)
            self.assertEqual(consumed['reset']['status'], 'consumed')
            self.assertNotIn(raw_reset, raw.decode('utf-8', 'replace'))
            self.assertNotIn(raw_reset, json.dumps(consumed))
            self.assert_http_error(
                self.request(
                    'POST', '/api/pilot/password-resets/consume',
                    body={'reset_token': raw_reset}, cookie=admin_cookie),
                401, FIXED_RESET_TOKEN, (raw_reset,))
            self.assert_raw_token_not_stored(raw_reset)

            # Exact 15-minute expiry boundary for a fresh reset token.
            reset_clock[0] += RESET_TTL_SECONDS
            status, requested, _headers, _raw = self.request(
                'POST', '/api/pilot/password-resets',
                body={'account_label': 'Synthetic A498 Reset Expiring'},
                cookie=admin_cookie)
            self.assertEqual(status, 201, requested)
            raw_reset_exp = requested['reset_token']
            reset_clock[0] += RESET_TTL_SECONDS
            self.assert_http_error(
                self.request(
                    'POST', '/api/pilot/password-resets/consume',
                    body={'reset_token': raw_reset_exp}, cookie=admin_cookie),
                401, FIXED_RESET_TOKEN, (raw_reset_exp,))
            with self.assertRaises(
                    pilot_password_resets.PasswordResetTokenError):
                self.service.pilot_password_resets.verify_reset(raw_reset_exp)
            self.assert_raw_token_not_stored(raw_reset_exp)

            # ---- invite token lifecycle ----
            status, created, _headers, _raw = self.request(
                'POST', '/api/pilot/invites', body={'role': 'member'},
                cookie=admin_cookie)
            self.assertEqual(status, 201, created)
            raw_invite = created['invite_token']
            invite_id = created['invite']['invite_id']
            self.assertRegex(
                raw_invite, r'^ati_[0-9a-f]{24}\.[A-Za-z0-9_-]{43}$')
            self.assertNotIn(raw_invite, json.dumps(created['invite']))
            self.assert_raw_token_not_stored(raw_invite)
            connection = sqlite3.connect(
                str(self.service.data_dir / 'pilot.sqlite3'), timeout=2)
            try:
                stored_hash = connection.execute(
                    'SELECT token_hash FROM pilot_invites WHERE invite_id=?',
                    (invite_id,)).fetchone()[0]
            finally:
                connection.close()
            self.assertEqual(
                stored_hash,
                hashlib.sha256(raw_invite.encode('ascii')).hexdigest())
            status, listing, _headers, raw_list = self.request(
                'GET', '/api/pilot/invites', cookie=admin_cookie)
            self.assertEqual(status, 200, listing)
            self.assertNotIn(raw_invite, raw_list.decode('utf-8', 'replace'))
            self.assertNotIn(raw_invite, json.dumps(
                self.service.pilot_invites.list_events(
                    self.alias_a), default=str))

            status, resent, _headers, _raw = self.request(
                'POST', f'/api/pilot/invites/{invite_id}/resend', body={},
                cookie=admin_cookie)
            self.assertEqual(status, 200, resent)
            raw_invite_new = resent['invite_token']
            self.assertNotEqual(raw_invite_new, raw_invite)
            self.assert_raw_token_not_stored(raw_invite_new)
            with self.assertRaises(
                    pilot_invites.TenantInviteTokenError) as old:
                self.service.pilot_invites.verify_invite(raw_invite)
            self.assertEqual(str(old.exception), FIXED_INVITE_TOKEN)
            self.assertNotIn(raw_invite, str(old.exception))
            self.assert_raw_token_not_stored(raw_invite)
            accepted = self.service.pilot_invites.accept_invite(raw_invite_new)
            self.assertEqual(accepted['invite_id'], invite_id)
            self.assertNotIn(raw_invite_new, json.dumps(accepted))
            for call in (
                    lambda: self.service.pilot_invites.accept_invite(
                        raw_invite_new),
                    lambda: self.service.pilot_invites.verify_invite(
                        raw_invite_new)):
                with self.assertRaises(
                        pilot_invites.TenantInviteTokenError) as replay:
                    call()
                self.assertEqual(str(replay.exception), FIXED_INVITE_TOKEN)
                self.assertNotIn(raw_invite_new, str(replay.exception))
            self.assert_raw_token_not_stored(raw_invite_new)

            # Exact 7-day invite expiry boundary.
            status, created_exp, _headers, _raw = self.request(
                'POST', '/api/pilot/invites', body={'role': 'member'},
                cookie=admin_cookie)
            self.assertEqual(status, 201, created_exp)
            raw_invite_exp = created_exp['invite_token']
            self.assert_raw_token_not_stored(raw_invite_exp)
            invite_clock[0] += INVITE_TTL_SECONDS
            with self.assertRaises(
                    pilot_invites.TenantInviteTokenError) as expired:
                self.service.pilot_invites.accept_invite(raw_invite_exp)
            self.assertEqual(str(expired.exception), FIXED_INVITE_TOKEN)
            self.assertNotIn(raw_invite_exp, str(expired.exception))
            self.assert_raw_token_not_stored(raw_invite_exp)

        log_text = output.getvalue()
        self.assert_absent(log_text, (
            raw_reset, raw_reset_exp, raw_invite, raw_invite_new,
            raw_invite_exp, TOKEN, self.service.csrf))
        lines = [line for line in log_text.splitlines() if line.strip()]
        self.assertEqual(len(lines), 2, log_text)
        for line in lines:
            record = json.loads(line)
            self.assertEqual(set(record), {
                'request_id', 'route', 'status', 'error_class'})
            self.assertEqual(
                record['route'], '/api/pilot/password-resets/consume')
            self.assertEqual(record['status'], 401)

    def test_repeated_failed_logins_after_rotation_trigger_lockout_and_recover(self):
        cookie_a2 = self.login(EMAIL_A2, PASSWORD_A2)[4]
        cookie_b1 = self.login(EMAIL_B1, PASSWORD_B1)[4]
        rotated = self.service.pilot_rotate_credential(
            self.tenant_a, EMAIL_A1, PASSWORD_A1, NEW_A1)
        self.assertEqual(rotated['status'], 'rotated')
        self.assert_http_error(
            self.request('GET', '/api/pilot/session', cookie=''),
            401, FIXED_SESSION)
        # Fresh session with the rotated password remains valid.
        status, login_payload, headers, _raw, cookie_a1_new = self.login(
            EMAIL_A1, NEW_A1)
        self.assertEqual(status, 200, login_payload)
        self.assert_session_cookie(cookie_a1_new, self.tenant_a, self.user_a1)
        # Five wrong attempts after rotation trigger existing lockout.
        output = io.StringIO()
        with redirect_stderr(output):
            for attempt in range(5):
                self.assert_http_error(
                    self.request('POST', '/api/pilot/login', body={
                        'email': EMAIL_A1, 'password': f'wrong-after-{attempt}'},
                        cookie=''),
                    401, FIXED_INVALID, (PASSWORD_A1, NEW_A1))
            locked = self.request(
                'POST', '/api/pilot/login',
                body={'email': EMAIL_A1, 'password': NEW_A1}, cookie='')
            self.assert_http_error(
                locked, 401, FIXED_INVALID, (PASSWORD_A1, NEW_A1))
            self.assertNotIn('locked', json.dumps(locked[1]).lower())
        self.assert_absent(output.getvalue(), (
            PASSWORD_A1, NEW_A1, TOKEN, self.service.csrf))
        # Lockout is user-scoped: same-tenant other user and other tenant work,
        # and the pre-existing new session is not silently revoked by failures.
        self.assert_session_cookie(cookie_a2, self.tenant_a, self.user_a2)
        self.assert_session_cookie(cookie_b1, self.tenant_b, self.user_b1)
        self.assertEqual(self.login(EMAIL_A2, PASSWORD_A2)[0], 200)
        self.assertEqual(self.login(EMAIL_B1, PASSWORD_B1)[0], 200)
        self.assert_session_cookie(cookie_a1_new, self.tenant_a, self.user_a1)
        events = [
            row['event'] for row in
            self.service.auth.audit_for_tenant(self.tenant_a)]
        self.assertIn('login_locked', events)
        # Operator reset clears the lockout with a new strong password.
        recovered = self.service.auth.reset_password(
            self.tenant_a, EMAIL_A1, 'synthetic-a498-alpha1-recovered-password')
        self.assertEqual(recovered['status'], 'password_reset')
        status, payload, _headers, _raw, recovered_cookie = self.login(
            EMAIL_A1, 'synthetic-a498-alpha1-recovered-password')
        self.assertEqual(status, 200, payload)
        self.assert_session_cookie(recovered_cookie, self.tenant_a, self.user_a1)
        self.assertEqual(self.login(EMAIL_A1, NEW_A1)[0], 401)


if __name__ == '__main__':
    unittest.main()

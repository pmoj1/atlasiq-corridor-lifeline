"""A477 focused pilot-gate proof for login throttling and brute-force lockout.

Synthetic local loopback HTTP + disposable private SQLite + fake in-memory
mail transport only: no real accounts, email, provider, deployment or
customer data. This file is tests-only; no production code is edited.

Audit findings proved below (existing behaviour, not invented):

- Pilot login has two fixed-window throttles before authentication:
  per-peer (20/min on local plain HTTP; proxy deployments raise it) and
  per-normalized-account (20/min, SHA-256 email key, independent of whether
  an account exists), both returning a generic 429 with no cookie.
- TenantAuthStore locks one account after 5 failed passwords for 900 seconds
  inside BEGIN IMMEDIATE; HTTP maps every auth failure (unknown, wrong, locked)
  to the same generic 401 "Invalid email or password" with no lockout oracle.
  Successful login within limits resets failures; another account and another
  tenant stay usable while one account is locked.
- TenantAuthStore's emailed 6-digit password-reset code has a 60s cooldown,
  3 issues/900s per user, and 5 wrong-code attempts invalidate the code.
  GATE GAP (documented here and in A477 DONE): a second immediate reset-code
  request for an existing account returns 429 while unknown emails always
  return 200 code_sent, so the transport-neutral route leaks account
  existence through the throttle response. Tests-only lane does not edit it.
- PilotPasswordResetRegistry enforces per-tenant+account-label request rate
  bounds (3/900s, 60s cooldown) and generic 429/401 responses, but its
  consume endpoint has no failed-attempt throttle/lockout. GATE GAP recorded.
- TenantInvitationStore and PilotInviteRegistry invite verify/accept surfaces
  return fixed generic token errors and are single-use, but have no rate
  limit or brute-force attempt lockout. GATE GAP recorded.
"""
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import re
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import tenant_auth
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_invitations import (
    InvitationAuthError, TenantInvitationStore,
)
from corridor_lifeline.pilot_invites import (
    PilotInviteRegistry, TenantInviteTokenError,
)
from corridor_lifeline.tenant_auth import (
    AuthError, MailSender, TenantAuthStore, dispatch_auth_route,
)

TOKEN = 'g' * 32
EMAIL_A = 'synthetic.gate.a@example.invalid'
EMAIL_A2 = 'synthetic.gate.a2@example.invalid'
EMAIL_B = 'synthetic.gate.b@example.invalid'
EMAIL_UNKNOWN = 'synthetic.gate.missing@example.invalid'
PASSWORD_A = 'synthetic-gate-horse-A1'
PASSWORD_A2 = 'synthetic-gate-horse-A2'
PASSWORD_B = 'synthetic-gate-horse-B1'
PASSWORD_NEW = 'synthetic-gate-new-horse-99'
RAW_RESET_RE = re.compile(r'^atpr_[0-9a-f]{24}\.[A-Za-z0-9_-]{43}$')
RAW_INVITE_RE = re.compile(r'^ati_[0-9a-f]{24}\.[A-Za-z0-9_-]{43}$')
INVALID_TOKEN = 'atpr_' + '0' * 24 + '.' + 'A' * 43
INVALID_INVITE = 'atli_inv_' + '0' * 24 + '.' + 'A' * 43


class FakeMailSender(MailSender):
    def __init__(self):
        self.messages = []

    def send_code(self, *, to_email, code, purpose, expires_at):
        self.messages.append({
            'to_email': to_email,
            'code': code,
            'purpose': purpose,
            'expires_at': expires_at,
        })


class LoginThrottleLockoutGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.clock = [1_700_000_000.0]
        self.service.auth._now = lambda: self.clock[0]
        self.reset_clock = [1_700_000_000.0]
        self.service.pilot_password_resets._now = lambda: self.reset_clock[0]
        self.tenant_a = self.service.auth.create_tenant('Synthetic Gate A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic Gate B')
        self.user_a = self.service.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.user_a2 = self.service.auth.create_user(
            self.tenant_a, EMAIL_A2, PASSWORD_A2, 'member')
        self.user_b = self.service.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD_B, 'admin')

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    # ---- helpers ----
    def request(self, path, body=None, cookie=''):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        req = Request(self.base + path, data=data, headers=headers,
                      method='POST' if data is not None else 'GET')
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw = resp.read()
        ctype = resp.headers.get('Content-Type') or ''
        payload = json.loads(raw) if 'json' in ctype else raw
        return resp.status, payload, resp.headers

    def login(self, email, password):
        return self.request('/api/pilot/login',
                            {'email': email, 'password': password})

    def login_cookie(self, email, password):
        status, payload, headers = self.login(email, password)
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def assert_login_error(self, response, expected_status, expected_message):
        status, payload, headers = response
        self.assertEqual(status, expected_status, payload)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], expected_message)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertRegex(payload['request_id'], r'^[0-9a-f]{32}$')
        self.assertNotIn('Set-Cookie', headers)
        blob = json.dumps(payload).lower()
        self.assertNotIn('locked', blob)
        for secret in (PASSWORD_A, PASSWORD_A2, PASSWORD_B, PASSWORD_NEW,
                       TOKEN, self.service.csrf):
            self.assertNotIn(secret.lower(), blob)
        return payload

    def assert_fixed_route_error(self, response, expected_status, expected_message):
        status, payload, headers = response
        self.assertEqual(status, expected_status, payload)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], expected_message)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertRegex(payload['request_id'], r'^[0-9a-f]{32}$')
        blob = json.dumps(payload).lower()
        self.assertNotIn('traceback', blob)
        self.assertNotIn('secret', blob)
        return payload

    def auth_row(self, email):
        with self.service.auth._lock:
            return self.service.auth._db.execute(
                'SELECT id, failed_attempts, locked_until FROM users'
                ' WHERE email=?', (email,)).fetchone()

    def session_count(self, email=None):
        with self.service.auth._lock:
            if email is None:
                return self.service.auth._db.execute(
                    'SELECT COUNT(*) FROM sessions').fetchone()[0]
            return self.service.auth._db.execute(
                'SELECT COUNT(*) FROM sessions WHERE user_id='
                '(SELECT id FROM users WHERE email=?)', (email,)).fetchone()[0]

    def age_login_limits(self, seconds=61):
        with self.service.lock:
            self.service.limits = {
                key: (since - seconds, count)
                for key, (since, count) in self.service.limits.items()
            }

    # ---- tests ----
    def test_login_lockout_threshold_expiry_isolation_and_generic_http(self):
        self.assertEqual(tenant_auth._MAX_FAILURES, 5)
        self.assertEqual(tenant_auth._LOCK_SECONDS, 900)
        output = io.StringIO()
        with redirect_stderr(output):
            # Four failures stay below threshold; the legitimate login works
            # and clears the failure counter.
            for _ in range(4):
                self.assert_login_error(
                    self.login(EMAIL_A, 'wrong-synthetic-password-1'),
                    401, 'Invalid email or password')
            row = self.auth_row(EMAIL_A)
            self.assertEqual(row['failed_attempts'], 4)
            self.assertEqual(row['locked_until'], 0)
            status, payload, headers = self.login(EMAIL_A, PASSWORD_A)
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload['principal']['tenant_id'], self.tenant_a)
            self.assertIn('atlasiq_pilot_session=', headers['Set-Cookie'])
            row = self.auth_row(EMAIL_A)
            self.assertEqual(row['failed_attempts'], 0)
            self.assertEqual(row['locked_until'], 0)

            # Five failures lock only this account for 15 minutes; HTTP remains
            # the same generic 401 for locked, wrong, and unknown identities.
            for _ in range(5):
                self.assert_login_error(
                    self.login(EMAIL_A, 'wrong-synthetic-password-2'),
                    401, 'Invalid email or password')
            locked = self.auth_row(EMAIL_A)
            self.assertEqual(locked['locked_until'], self.clock[0] + 900)
            self.assertEqual(locked['failed_attempts'], 0)
            responses = [
                self.login(EMAIL_A, PASSWORD_A),
                self.login(EMAIL_A, 'still-wrong-synthetic-password'),
                self.login(EMAIL_UNKNOWN, 'wrong-synthetic-password-3'),
            ]
            for response in responses:
                self.assert_login_error(
                    response, 401, 'Invalid email or password')
            self.assertEqual(
                [{k: v for k, v in response[1].items() if k != 'request_id'}
                 for response in responses],
                [{'error': 'Invalid email or password'}] * 3)
            self.assertEqual(self.session_count(EMAIL_A), 1)
            self.assertEqual(self.session_count(EMAIL_UNKNOWN), 0)

            # Isolation: another account in the same tenant and the other
            # tenant both keep working while account A is locked.
            status, payload, headers = self.login(EMAIL_A2, PASSWORD_A2)
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload['principal']['tenant_id'], self.tenant_a)
            status, payload, headers = self.login(EMAIL_B, PASSWORD_B)
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload['principal']['tenant_id'], self.tenant_b)
            self.assertEqual(
                self.service.auth._db.execute(
                    'SELECT COUNT(*) FROM users WHERE email=?',
                    (EMAIL_UNKNOWN,)).fetchone()[0], 0)

            # Lock expires after 900 seconds: 899 still denied generically;
            # 901 works again and clears lock state.
            self.clock[0] += 899
            self.assert_login_error(
                self.login(EMAIL_A, PASSWORD_A),
                401, 'Invalid email or password')
            self.clock[0] += 2
            status, payload, headers = self.login(EMAIL_A, PASSWORD_A)
            self.assertEqual(status, 200, payload)
            self.assertIn('atlasiq_pilot_session=', headers['Set-Cookie'])
            unlocked = self.auth_row(EMAIL_A)
            self.assertEqual(unlocked['failed_attempts'], 0)
            self.assertEqual(unlocked['locked_until'], 0)

            audit_a = self.service.auth.audit_for_tenant(self.tenant_a)
            audit_b = self.service.auth.audit_for_tenant(self.tenant_b)
            self.assertIn('login_locked', [row['event'] for row in audit_a])
            self.assertNotIn('login_locked', [row['event'] for row in audit_b])
            self.assertTrue(all(row['tenant_id'] == self.tenant_b
                                for row in audit_b))
            for secret in (PASSWORD_A, PASSWORD_A2, PASSWORD_B,
                           'wrong-synthetic-password'):
                self.assertNotIn(secret, json.dumps(audit_a))
                self.assertNotIn(secret, json.dumps(audit_b))
            self.assertTrue(self.service.auth.verify_audit_chain()['ok'])

    def test_http_login_peer_limit_generic_429_no_session_and_window_recovery(self):
        self.assertEqual(self.service.pilot_login_peer_limit(), 20)
        self.assertEqual(self.service.pilot_login_account_limit, 20)
        self.assertEqual(self.service.limited(('synthetic-probe', 'key'), 1), False)
        self.assertTrue(self.service.limited(('synthetic-probe', 'key'), 1))
        # Fresh interface for the actual proof below.
        self.service.limits = {}
        output = io.StringIO()
        with redirect_stderr(output):
            for index in range(20):
                self.assert_login_error(
                    self.login(f'synthetic.unknown.{index}@example.invalid',
                               'wrong-synthetic-password-1'),
                    401, 'Invalid email or password')
            self.assertEqual(self.session_count(), 0)
            # 21st peer attempt is generic 429 even with valid credentials for
            # an existing account; 22nd for an unknown account is identical.
            self.assert_login_error(
                self.login(EMAIL_A, PASSWORD_A),
                429, 'Too many sign-in attempts; wait one minute')
            self.assert_login_error(
                self.login(EMAIL_UNKNOWN, 'wrong-synthetic-password-2'),
                429, 'Too many sign-in attempts; wait one minute')
            self.assertEqual(self.session_count(), 0)
            # One minute fixed window recovery: legitimate login works.
            self.age_login_limits(61)
            status, payload, headers = self.login(EMAIL_A, PASSWORD_A)
            self.assertEqual(status, 200, payload)
            self.assertIn('atlasiq_pilot_session=', headers['Set-Cookie'])
            self.assertEqual(self.session_count(EMAIL_A), 1)

    def test_http_account_limit_normalized_per_account_and_isolated(self):
        # Raise only the shared-peer bucket to model proxy deployments and
        # isolate the per-account limiter proof.
        self.service.pilot_login_peer_limit = lambda: 1000
        output = io.StringIO()
        with redirect_stderr(output):
            # Legitimate login works within the 20/min account limit, with
            # email normalization/casefold hitting the same account bucket.
            for _ in range(20):
                status, payload, headers = self.login(EMAIL_A.upper(), PASSWORD_A)
                self.assertEqual(status, 200, payload)
                self.assertIn('atlasiq_pilot_session=', headers['Set-Cookie'])
            self.assert_login_error(
                self.login(EMAIL_A, PASSWORD_A),
                429, 'Too many sign-in attempts; wait one minute')
            self.assertEqual(self.session_count(EMAIL_A), 20)

            # Unknown accounts receive the same account limiter (no existence
            # oracle): 20 generic 401s then generic 429 on the same normalized
            # key, while other accounts/tenants are unaffected.
            for index in range(20):
                variant = (EMAIL_UNKNOWN.upper() if index % 2
                           else f'  {EMAIL_UNKNOWN}  ')
                self.assert_login_error(
                    self.login(variant, 'wrong-synthetic-password-1'),
                    401, 'Invalid email or password')
            self.assert_login_error(
                self.login(EMAIL_UNKNOWN, 'wrong-synthetic-password-2'),
                429, 'Too many sign-in attempts; wait one minute')
            status, payload, _headers = self.login(EMAIL_A2, PASSWORD_A2)
            self.assertEqual(status, 200, payload)
            status, payload, _headers = self.login(EMAIL_B, PASSWORD_B)
            self.assertEqual(status, 200, payload)

            # Window expiry resets both account buckets; A2/B logins from above
            # did not consume A's or unknown's bucket.
            self.age_login_limits(61)
            status, payload, _headers = self.login(EMAIL_A, PASSWORD_A)
            self.assertEqual(status, 200, payload)
            self.assert_login_error(
                self.login(EMAIL_UNKNOWN, 'wrong-synthetic-password-3'),
                401, 'Invalid email or password')
            self.assertNotIn('locked', json.dumps(
                self.service.auth.audit_for_tenant(self.tenant_a)).lower())

    def test_password_reset_code_throttle_attempt_cap_and_existence_gap(self):
        # GATE GAP: TenantAuthStore email-code reset throttles per existing
        # user (60s cooldown, 3/900s, 5 wrong attempts invalidate) but returns
        # 429 for a throttled existing account while unknown emails always get
        # 200 code_sent, so the transport-neutral route exposes existence
        # through the throttle response. Tests-only lane records this gap
        # instead of inventing/weakening production behaviour.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        clock = [1_700_100_000.0]
        sender = FakeMailSender()
        store = TenantAuthStore(str(Path(tmp.name) / 'gate-auth.sqlite3'),
                                iterations=1000, now=lambda: clock[0])
        self.addCleanup(store.close)
        tenant = store.create_tenant('Synthetic Reset Code Tenant')
        store.create_user(tenant, EMAIL_A, PASSWORD_A, 'admin')
        store.create_user(tenant, EMAIL_A2, PASSWORD_A2, 'member')

        def reset_request(email):
            return dispatch_auth_route(
                store, 'POST', '/api/auth/password-reset/request',
                {'email': email}, mail_sender=sender)

        def reset_confirm(email, code, new_password=PASSWORD_NEW):
            return dispatch_auth_route(
                store, 'POST', '/api/auth/password-reset/confirm',
                {'email': email, 'code': code,
                 'new_password': new_password}, mail_sender=sender)

        t0 = clock[0]
        status, first = reset_request(EMAIL_A)
        self.assertEqual(status, 200)
        self.assertEqual(first, {'status': 'code_sent',
                                 'code_expires_in_seconds': 600})
        self.assertEqual(len(sender.messages), 1)
        self.assertEqual(sender.messages[0]['purpose'], 'password_reset')
        status, throttled = reset_request(EMAIL_A)
        self.assertEqual(status, 429)
        self.assertEqual(throttled,
                         {'error': 'Too many verification code requests; try again later'})
        self.assertEqual(len(sender.messages), 1)

        # Unknown account response is identical on first request and remains
        # unthrottled; documented GATE GAP differential: 200 vs existing 429.
        status_u1, body_u1 = reset_request(EMAIL_UNKNOWN)
        status_u2, body_u2 = reset_request(EMAIL_UNKNOWN)
        self.assertEqual((status_u1, body_u1),
                         (200, {'status': 'code_sent',
                                'code_expires_in_seconds': 600}))
        self.assertEqual((status_u2, body_u2),
                         (200, {'status': 'code_sent',
                                'code_expires_in_seconds': 600}))
        self.assertEqual(len(sender.messages), 1)

        # Cooldown 60s: new code supersedes old; another user has own bucket.
        clock[0] += 60
        status, second = reset_request(EMAIL_A)
        self.assertEqual(status, 200)
        self.assertEqual(second, first)
        code = sender.messages[-1]['code']
        self.assertRegex(code, r'^[0-9]{6}$')
        status, other = reset_request(EMAIL_A2)
        self.assertEqual(status, 200)
        self.assertEqual(other, first)

        # Three wrong attempts then success would work under 5-attempt cap;
        # here prove 5 wrong attempts invalidate the active code and stay
        # generic with no secret/code echo.
        bad = '000000' if code != '000000' else '111111'
        for _ in range(5):
            status, body = reset_confirm(EMAIL_A, bad)
            self.assertEqual(status, 400)
            self.assertEqual(body, {'error': 'Invalid or expired password reset code'})
            self.assertNotIn(code, json.dumps(body))
        status, body = reset_confirm(EMAIL_A, code)
        self.assertEqual(status, 400)
        self.assertEqual(body, {'error': 'Invalid or expired password reset code'})
        self.assertEqual(store._db.execute(
            'SELECT c.attempts, c.invalidated_at FROM auth_codes c'
            ' JOIN users u ON u.id=c.user_id'
            ' WHERE u.email=? AND c.purpose=? ORDER BY c.id DESC LIMIT 1',
            (EMAIL_A, 'password_reset')).fetchone()['attempts'], 5)
        self.assertTrue(store.authenticate(EMAIL_A, PASSWORD_A)[0])

        # 3-issues/900s window plus 60s cooldown: issues at t0, t0+60 and
        # t0+120 fill the window, so t0+180 is blocked; aging past 900s allows.
        clock[0] += 60
        status, _body = reset_request(EMAIL_A)
        self.assertEqual(status, 200)
        clock[0] += 60
        status, fourth = reset_request(EMAIL_A)
        self.assertEqual(status, 429)
        self.assertEqual(fourth,
                         {'error': 'Too many verification code requests; try again later'})
        # Window expiry at t0+901 (first issue t0 aged out) allows again.
        clock[0] = t0 + 901
        status, fresh = reset_request(EMAIL_A)
        self.assertEqual(status, 200)
        self.assertEqual(fresh, first)
        fresh_code = sender.messages[-1]['code']
        status, confirmed = reset_confirm(EMAIL_A, fresh_code)
        self.assertEqual(status, 200)
        self.assertEqual(confirmed['status'], 'password_reset')
        self.assertNotIn(fresh_code, json.dumps(confirmed))
        self.assertTrue(store.authenticate(EMAIL_A, PASSWORD_NEW)[0])
        with self.assertRaises(AuthError):
            store.authenticate(EMAIL_A, PASSWORD_A)
        self.assertTrue(store.verify_audit_chain()['ok'])

    def test_password_reset_token_request_limits_and_consume_throttle_gap(self):
        output = io.StringIO()
        with redirect_stderr(output):
            cookie_a = self.login_cookie(EMAIL_A, PASSWORD_A)
            cookie_b = self.login_cookie(EMAIL_B, PASSWORD_B)
            reset_t0 = self.reset_clock[0]
            status, first, _headers = self.request(
                '/api/pilot/password-resets',
                {'account_label': 'Synthetic Gate Reset Label'}, cookie_a)
            self.assertEqual(status, 201, first)
            raw_first = first['reset_token']
            self.assertRegex(raw_first, RAW_RESET_RE)
            self.assertNotIn(raw_first, json.dumps(first['reset']))
            self.assertIs(first['account_lookup_performed'], False)
            self.assertIs(first['email_sent'], False)
            self.assertEqual(first['external_calls'], 0)

            # Immediate repeat -> fixed generic 429 with no new row.
            self.assert_fixed_route_error(
                self.request('/api/pilot/password-resets',
                             {'account_label': 'Synthetic Gate Reset Label'},
                             cookie_a),
                429, 'Too many reset requests; try again later')
            module_a = self.service._pilot_module_tenant_key(self.tenant_a)
            module_b = self.service._pilot_module_tenant_key(self.tenant_b)
            self.assertEqual(
                self.service.pilot_password_resets.status_summary(
                    module_a)['total'], 1)

            # Other label and other tenant have independent request buckets;
            # cross-tenant token consume is generic and does not burn token.
            status, other_label, _headers = self.request(
                '/api/pilot/password-resets',
                {'account_label': 'Synthetic Gate Other Label'}, cookie_a)
            self.assertEqual(status, 201, other_label)
            status, tenant_b_reset, _headers = self.request(
                '/api/pilot/password-resets',
                {'account_label': 'Synthetic Gate Reset Label'}, cookie_b)
            self.assertEqual(status, 201, tenant_b_reset)
            raw_b = tenant_b_reset['reset_token']
            self.assert_fixed_route_error(
                self.request('/api/pilot/password-resets/consume',
                             {'reset_token': raw_b}, cookie_a),
                401, 'Invalid or expired reset token')
            self.assertEqual(
                self.service.pilot_password_resets.verify_reset(
                    raw_b)['status'], 'active')

            # GATE GAP: repeated invalid consume attempts are generic 401 but
            # there is no failed-attempt throttle or lockout on this endpoint;
            # a valid token still consumes afterwards (high-entropy token is
            # the only control). Proven honestly, not invented.
            statuses = []
            for _ in range(8):
                response = self.request('/api/pilot/password-resets/consume',
                                        {'reset_token': INVALID_TOKEN}, cookie_a)
                self.assert_fixed_route_error(
                    response, 401, 'Invalid or expired reset token')
                statuses.append(response[0])
            self.assertEqual(statuses, [401] * 8)
            status, consumed, _headers = self.request(
                '/api/pilot/password-resets/consume',
                {'reset_token': raw_first}, cookie_a)
            self.assertEqual(status, 200, consumed)
            self.assertEqual(consumed['reset']['status'], 'consumed')

            # Cooldown 60s, 3 requests per 900s per tenant+label; other label
            # remains independent; after window aging request allowed again.
            self.reset_clock[0] = reset_t0 + 61
            status, _second, _headers = self.request(
                '/api/pilot/password-resets',
                {'account_label': 'Synthetic Gate Reset Label'}, cookie_a)
            self.assertEqual(status, 201)
            self.reset_clock[0] = reset_t0 + 122
            status, _third, _headers = self.request(
                '/api/pilot/password-resets',
                {'account_label': 'Synthetic Gate Reset Label'}, cookie_a)
            self.assertEqual(status, 201)
            self.reset_clock[0] = reset_t0 + 183
            self.assert_fixed_route_error(
                self.request('/api/pilot/password-resets',
                             {'account_label': 'Synthetic Gate Reset Label'},
                             cookie_a),
                429, 'Too many reset requests; try again later')
            self.reset_clock[0] = reset_t0 + 900
            status, recovered, _headers = self.request(
                '/api/pilot/password-resets',
                {'account_label': 'Synthetic Gate Reset Label'}, cookie_a)
            self.assertEqual(status, 201, recovered)
            self.assertIs(recovered['account_lookup_performed'], False)
            self.assertEqual(
                self.service.pilot_password_resets.status_summary(
                    module_b)['total'], 1)

    def test_invite_accept_surfaces_generic_single_use_without_throttle_gap(self):
        # GATE GAP: both invitation accept implementations return fixed
        # generic token errors and atomic single-use acceptance, but neither
        # has a rate limit or brute-force attempt lockout on verify/accept.
        # Tests-only lane records the gap; no production behaviour asserted
        # that does not exist.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        auth = TenantAuthStore(root / 'auth.sqlite3', iterations=1000)
        self.addCleanup(auth.close)
        tenant = auth.create_tenant('Synthetic Invite Gate Tenant')
        invitations = TenantInvitationStore(root, now=lambda: time.time())
        self.addCleanup(invitations.close)
        issued = invitations.issue_invitation(
            tenant, email='synthetic.invitee@example.invalid', role='member')
        invite_token = issued['invite_token']
        self.assertRegex(invite_token, r'^atli_inv_[0-9a-f]{24}\.[A-Za-z0-9_-]{43}$')

        # Repeated malformed/unknown accept attempts stay generic and do not
        # lock or mutate the valid invitation (no attempt counter exists).
        for bad in ('malformed-invite-token', INVALID_INVITE,
                    'atli_inv_' + 'f' * 24 + '.short'):
            for _ in range(3):
                with self.assertRaises(InvitationAuthError) as caught:
                    invitations.accept_invitation(bad)
                self.assertEqual(str(caught.exception),
                                 'Invalid or expired invitation')
                self.assertNotIn(bad, str(caught.exception))
                with self.assertRaises(InvitationAuthError) as caught:
                    invitations.verify_invitation(bad)
                self.assertEqual(str(caught.exception),
                                 'Invalid or expired invitation')
        self.assertEqual(invitations.verify_invitation(invite_token)['status'],
                         'active')
        accepted = invitations.accept_invitation(
            invite_token, password=PASSWORD_NEW, auth=auth)
        self.assertEqual(accepted['status'], 'accepted')
        self.assertEqual(accepted['tenant_id'], tenant)
        self.assertEqual(accepted['email'], 'synthetic.invitee@example.invalid')
        self.assertEqual(accepted['role'], 'member')
        self.assertIsNotNone(accepted['accepted_user_id'])
        with auth._lock:
            row = auth._db.execute(
                'SELECT failed_attempts, locked_until FROM users WHERE id=?',
                (accepted['accepted_user_id'],)).fetchone()
        self.assertEqual(row['failed_attempts'], 0)
        self.assertEqual(row['locked_until'], 0)
        self.assertTrue(auth.authenticate(
            'synthetic.invitee@example.invalid', PASSWORD_NEW)[0])
        with self.assertRaises(InvitationAuthError):
            invitations.accept_invitation(invite_token)

        # PilotInviteRegistry accept/verify has the same generic single-use
        # behaviour and no throttling/attempt lockout either.
        with PilotInviteRegistry(':memory:', now=time.time) as registry:
            created = registry.create_invite(
                'tenant_alpha', role='member', actor='gate-admin')
            raw_invite = created['invite_token']
            self.assertRegex(raw_invite, RAW_INVITE_RE)
            for attempt in range(8):
                bad = (INVALID_INVITE if attempt % 2
                       else f'unknown-invite-{attempt}')
                with self.assertRaises(TenantInviteTokenError) as caught:
                    registry.accept_invite(bad)
                self.assertEqual(str(caught.exception),
                                 'Invalid or expired invite')
                self.assertNotIn(bad, str(caught.exception))
                with self.assertRaises(TenantInviteTokenError):
                    registry.verify_invite(bad)
            self.assertEqual(
                registry.verify_invite(raw_invite)['status'], 'active')
            accepted_legacy = registry.accept_invite(raw_invite)
            self.assertEqual(accepted_legacy['status'], 'accepted')
            self.assertEqual(accepted_legacy['tenant_id'], 'tenant_alpha')
            with self.assertRaises(TenantInviteTokenError):
                registry.accept_invite(raw_invite)


if __name__ == '__main__':
    unittest.main()

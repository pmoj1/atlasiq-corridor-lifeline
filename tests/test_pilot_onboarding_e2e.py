"""A466 pilot tenant onboarding end-to-end backend integration tests.

Synthetic loopback server + disposable private SQLite only. Composes the
existing A296 provisioning module, A439 invite registry, A444 password-reset
registry, A445 MFA TOTP store, real ``MiningService`` pilot routes and
``TenantAuthStore`` in-process on one shared data directory.

Onboarding sequence proved:
- provision synthetic tenant + first admin with a one-time credential (A296);
- authenticate the provisioned admin through ``/api/pilot/login`` and access
  authenticated pilot routes;
- create an invite through the admin-only route, verify/accept it once at the
  registry boundary and create the invited account through the auth store;
- request/consume a password-reset token through the admin-only routes, apply
  the password change through ``TenantAuthStore.reset_password`` and prove old
  sessions/passwords are rejected;
- enrol/confirm/verify MFA TOTP and recovery codes through the module API on
  the same ``pilot.sqlite3`` used by the live service;
- prove authenticated pilot route access, spoofed tenant/actor rejection,
  cross-tenant denial/indistinguishability and no raw-secret leakage in route
  logs, audit responses or protected storage tables.

Honest wiring boundaries (no production routes added by this test lane):
- invite acceptance, invited-account creation, password hash change after reset
  token consumption, and MFA enrolment/verification are module APIs; no HTTP
  accept-invite, password-change or MFA routes were observed in
  ``mining_server.py`` / ``pilot-openapi.json``;
- the reset consume route only consumes the A444 token; it does not change an
  auth password or revoke sessions by itself;
- A445 intentionally stores the TOTP shared secret in private SQLite; this test
  asserts the secret is returned once and absent from public metadata, events,
  route logs and audit, not absent from its own private enrolment table.

No frontend/UI/templates, deployment, network beyond loopback, real email/buyer
contact, real credentials, signups, provider calls, spending or package
installs. All data is deterministic synthetic fixture data.
"""
import base64
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import pilot_mfa_totp as mfa
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_invites import (
    INVALID_TOKEN_MESSAGE as INVALID_INVITE_MESSAGE,
    TenantInviteTokenError,
)
from corridor_lifeline.pilot_password_resets import (
    INVALID_TOKEN_MESSAGE as INVALID_RESET_MESSAGE,
)
from corridor_lifeline.pilot_tenant_provisioning import TenantProvisioner
from corridor_lifeline.tenant_auth import AuthError

TOKEN = 't' * 32
BASE = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
STEP = timedelta(seconds=30)

TENANT_A_NAME = 'Synthetic A466 Onboarding Tenant A'
TENANT_B_NAME = 'Synthetic A466 Onboarding Tenant B'
ADMIN_A_EMAIL = 'synthetic.a466.admin.a@example.invalid'
ADMIN_B_EMAIL = 'synthetic.a466.admin.b@example.invalid'
MEMBER_A_EMAIL = 'synthetic.a466.member.a@example.invalid'
PASSWORD_1 = 'synthetic-a466-member-password-1'
PASSWORD_2 = 'synthetic-a466-member-password-2'
PASSWORD_CROSS_TENANT = 'synthetic-a466-cross-tenant-password-3'
SITE_ID = 'synthetic-a466-site-a'
ACCOUNT_LABEL = 'synthetic-a466-member-account'

SYNTHETIC_TOTP_SECRET = base64.b32encode(
    b'A466 synthetic onboarding TOTP secret 01').decode('ascii').rstrip('=')

RAW_INVITE_RE = re.compile(r'^ati_[0-9a-f]{24}\.[A-Za-z0-9_-]{43}$')
RAW_RESET_RE = re.compile(r'^atpr_[0-9a-f]{24}\.[A-Za-z0-9_-]{43}$')
RECOVERY_CODE_RE = re.compile(r'^[0-9A-F]{4}(?:-[0-9A-F]{4}){3}$')
LEAK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError',
                'RuntimeError')


class DeterministicRecoveryCodes:
    """Deterministic synthetic recovery-code generator for one confirmation."""

    def __init__(self):
        self._index = 0

    def __call__(self):
        raw = f'{self._index:016X}'
        self._index += 1
        return '-'.join(raw[offset:offset + 4] for offset in range(0, 16, 4))


class PilotOnboardingE2ETests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='a466-onboarding-')
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name) / 'pilot-data'
        with TenantProvisioner(
                self.data_dir, auth_iterations=1000) as provisioner:
            self.provision_a = provisioner.provision(
                TENANT_A_NAME, ADMIN_A_EMAIL)
            self.provision_b = provisioner.provision(
                TENANT_B_NAME, ADMIN_B_EMAIL)
        self.tenant_a = self.provision_a['tenant_id']
        self.tenant_b = self.provision_b['tenant_id']
        for result, email in (
                (self.provision_a, ADMIN_A_EMAIL),
                (self.provision_b, ADMIN_B_EMAIL)):
            self.assertEqual(result['status'], 'provisioned')
            self.assertEqual(result['role'], 'admin')
            self.assertEqual(result['admin_email'], email)
            self.assertIs(result['credential_issued_once'], True)
            self.assertRegex(result['one_time_credential'],
                             r'^otc_[A-Za-z0-9_-]{20,}$')
        self.assertNotEqual(self.tenant_a, self.tenant_b)
        self.auth_path = self.data_dir / 'auth.sqlite3'
        self.pilot_path = self.data_dir / 'pilot.sqlite3'
        self.service = MiningService(
            self.data_dir, TOKEN, auth_iterations=1000, pilot_only=True)
        self.addCleanup(self.service.close)
        self.service.pilot_invites._now = lambda: BASE
        self.service.pilot_password_resets._now = lambda: BASE
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, method, path, *, body=None, raw_body=None,
                cookie='', csrf=True, origin=True):
        headers = {'Host': self.base.split('//', 1)[1]}
        if origin:
            headers['Origin'] = self.base
        if csrf:
            headers['X-AtlasIQ-Token'] = self.service.csrf
        if cookie:
            headers['Cookie'] = cookie
        data = None
        content_type = 'application/json'
        if raw_body is not None:
            data = raw_body
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
        elif method in ('POST', 'DELETE'):
            data = b''
        if data is not None:
            headers['Content-Type'] = content_type
        req = Request(
            self.base + path, data=data, headers=headers, method=method)
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw = resp.read()
        ctype = resp.headers.get('Content-Type') or ''
        payload = json.loads(raw) if 'json' in ctype else raw
        return resp.status, payload, resp.headers, raw

    def login(self, email, password):
        status, payload, headers, _raw = self.request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password}, cookie='')
        self.assertEqual(status, 200, payload)
        cookie = headers['Set-Cookie'].split(';', 1)[0]
        self.assertIn('=', cookie)
        return cookie

    def assert_fixed_error(self, response, status, message, secrets=()):
        code, payload, headers, raw = response
        self.assertEqual(code, status, payload)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], message)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertRegex(payload['request_id'], r'^[0-9a-f]{32}$')
        self.assertTrue(
            (headers.get('Content-Type') or '').startswith(
                'application/json'))
        blob = json.dumps(payload)
        for marker in LEAK_MARKERS:
            self.assertNotIn(marker, blob)
        self.assertNotIn(TOKEN, blob)
        self.assertNotIn(self.service.csrf, blob)
        for secret in secrets:
            self.assertNotIn(secret, blob)
            self.assertNotIn(secret.encode('utf-8'), raw)
        return payload

    def assert_delivery_flags(self, payload, *, reset=False):
        self.assertIs(payload['email_sent'], False)
        self.assertIs(payload['notification_sent'], False)
        self.assertEqual(payload['delivery_status'], 'not_sent')
        self.assertEqual(payload['external_calls'], 0)
        if reset:
            self.assertIs(payload['account_lookup_performed'], False)

    def assert_no_secrets(self, text, secrets):
        for secret in secrets:
            self.assertNotIn(secret, text)

    def table_dump(self, db_path, table):
        with sqlite3.connect(str(db_path)) as db:
            rows = db.execute(f'SELECT * FROM "{table}"').fetchall()
        return '\n'.join(repr(row) for row in rows)

    def create_invite(self, cookie, role='member'):
        status, payload, _headers, _raw = self.request(
            'POST', '/api/pilot/invites', body={'role': role}, cookie=cookie)
        self.assertEqual(status, 201, payload)
        self.assertEqual(set(payload), {
            'invite_token', 'invite', 'email_sent', 'notification_sent',
            'delivery_status', 'external_calls'})
        self.assert_delivery_flags(payload)
        self.assertRegex(payload['invite_token'], RAW_INVITE_RE)
        return payload

    def request_reset(self, cookie, account_label=ACCOUNT_LABEL):
        status, payload, _headers, _raw = self.request(
            'POST', '/api/pilot/password-resets',
            body={'account_label': account_label}, cookie=cookie)
        self.assertEqual(status, 201, payload)
        self.assertEqual(set(payload), {
            'reset_token', 'reset', 'email_sent', 'notification_sent',
            'delivery_status', 'account_lookup_performed', 'external_calls'})
        self.assert_delivery_flags(payload, reset=True)
        self.assertRegex(payload['reset_token'], RAW_RESET_RE)
        return payload

    def mfa_store(self):
        store = mfa.PilotMFATOTPStore(
            str(self.pilot_path), now=lambda: BASE,
            secret_generator=lambda: SYNTHETIC_TOTP_SECRET,
            recovery_code_generator=DeterministicRecoveryCodes())
        self.addCleanup(store.close)
        return store

    def test_provisioned_admins_authenticate_through_pilot_routes(self):
        logs = io.StringIO()
        credentials = (
            self.provision_a['one_time_credential'],
            self.provision_b['one_time_credential'])
        with redirect_stderr(logs):
            cookie_a = self.login(
                ADMIN_A_EMAIL, self.provision_a['one_time_credential'])
            cookie_b = self.login(
                ADMIN_B_EMAIL, self.provision_b['one_time_credential'])
            status, payload, _headers, _raw = self.request(
                'GET', '/api/pilot/session', cookie=cookie_a)
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload['principal']['email'], ADMIN_A_EMAIL)
            self.assertEqual(payload['principal']['tenant_id'], self.tenant_a)
            self.assertEqual(payload['principal']['role'], 'admin')
            status, payload, _headers, _raw = self.request(
                'GET', '/api/pilot/session', cookie=cookie_b)
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload['principal']['email'], ADMIN_B_EMAIL)
            self.assertEqual(payload['principal']['tenant_id'], self.tenant_b)
            status, payload, _headers, _raw = self.request(
                'GET', '/api/pilot/sites', cookie=cookie_a)
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload['items'], [])
            self.assertEqual(payload['count'], 0)
        self.assert_no_secrets(logs.getvalue(), (
            *credentials, TOKEN, self.service.csrf))
        metadata = self.table_dump(self.auth_path, 'tenant_provisioning')
        self.assert_no_secrets(metadata, credentials)
        password_hashes = self.table_dump(self.auth_path, 'users')
        self.assert_no_secrets(password_hashes, credentials)
        self.assertIn('pbkdf2_sha256$', password_hashes)

    def test_invite_route_accept_account_setup_and_member_boundary(self):
        logs = io.StringIO()
        raw_tokens = []
        with redirect_stderr(logs):
            cookie_admin = self.login(
                ADMIN_A_EMAIL, self.provision_a['one_time_credential'])
            # The invite flow does not create the member account until the
            # auth store is called after acceptance.
            self.assert_fixed_error(
                self.request(
                    'POST', '/api/pilot/login',
                    body={'email': MEMBER_A_EMAIL, 'password': PASSWORD_1},
                    cookie=''),
                401, 'Invalid email or password', secrets=(PASSWORD_1,))
            created = self.create_invite(cookie_admin)
            raw_invite = created['invite_token']
            raw_tokens.append(raw_invite)
            invite = created['invite']
            self.assertEqual(invite['tenant_id'], self.tenant_a)
            self.assertEqual(invite['role'], 'member')
            self.assertEqual(invite['status'], 'active')
            self.assertEqual(invite['created_by'], '[REDACTED]')
            self.assertIs(invite['token_plaintext_stored'], False)
            self.assertEqual(invite['token_hash_algorithm'], 'sha256')
            self.assertNotIn(raw_invite, json.dumps(invite))
            module_key = self.service._pilot_module_tenant_key(self.tenant_a)
            self.assertEqual(
                self.service.pilot_invites.verify_invite(raw_invite)['status'],
                'active')
            accepted = self.service.pilot_invites.accept_invite(
                raw_invite, actor='synthetic-a466-invite-accept',
                at=BASE)
            self.assertEqual(accepted['status'], 'accepted')
            self.assertEqual(accepted['role'], 'member')
            self.assertEqual(accepted['tenant_id'], module_key)
            self.assertNotIn(raw_invite, json.dumps(accepted))
            with self.assertRaises(TenantInviteTokenError) as replay:
                self.service.pilot_invites.accept_invite(
                    raw_invite, actor='synthetic-a466-replay', at=BASE)
            self.assertEqual(str(replay.exception), INVALID_INVITE_MESSAGE)
            self.assert_fixed_error(
                self.request(
                    'POST', '/api/pilot/login',
                    body={'email': MEMBER_A_EMAIL, 'password': PASSWORD_1},
                    cookie=''),
                401, 'Invalid email or password', secrets=(PASSWORD_1,))
            member_uid = self.service.auth.create_user(
                self.tenant_a, MEMBER_A_EMAIL, PASSWORD_1,
                accepted['role'])
            self.assertRegex(member_uid, r'^usr_[0-9a-f]{16}$')
            cookie_member = self.login(MEMBER_A_EMAIL, PASSWORD_1)
            status, payload, _headers, _raw = self.request(
                'GET', '/api/pilot/session', cookie=cookie_member)
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload['principal']['email'], MEMBER_A_EMAIL)
            self.assertEqual(payload['principal']['tenant_id'], self.tenant_a)
            self.assertEqual(payload['principal']['role'], 'member')
            status, payload, _headers, _raw = self.request(
                'GET', '/api/pilot/sites', cookie=cookie_member)
            self.assertEqual(status, 200, payload)
            self.assert_fixed_error(
                self.request(
                    'GET', '/api/pilot/invites', cookie=cookie_member),
                403, 'Not authorised')
            status, listing, _headers, _raw = self.request(
                'GET', '/api/pilot/invites', cookie=cookie_admin)
            self.assertEqual(status, 200, listing)
            self.assertEqual(listing['count'], 1)
            self.assertEqual(len(listing['items']), 1)
            listed = listing['items'][0]
            self.assertEqual(listed['invite_id'], invite['invite_id'])
            self.assertEqual(listed['status'], 'accepted')
            self.assertEqual(listed['tenant_id'], self.tenant_a)
            self.assertNotIn('invite_token', listing)
            self.assertNotIn(raw_invite, json.dumps(listing))
        secrets = (
            self.provision_a['one_time_credential'], raw_invite,
            PASSWORD_1, TOKEN, self.service.csrf)
        self.assert_no_secrets(logs.getvalue(), secrets)
        invite_dump = self.table_dump(self.pilot_path, 'pilot_invites')
        self.assertNotIn(raw_invite, invite_dump)
        self.assertIn(
            hashlib.sha256(raw_invite.encode('utf-8')).hexdigest(),
            invite_dump)
        self.assertNotIn(
            raw_invite,
            self.table_dump(self.pilot_path, 'pilot_invite_events'))

    def test_password_reset_routes_and_auth_change_revoke_sessions(self):
        logs = io.StringIO()
        with redirect_stderr(logs):
            cookie_admin_a = self.login(
                ADMIN_A_EMAIL, self.provision_a['one_time_credential'])
            cookie_admin_b = self.login(
                ADMIN_B_EMAIL, self.provision_b['one_time_credential'])
            self.service.auth.create_user(
                self.tenant_a, MEMBER_A_EMAIL, PASSWORD_1, 'member')
            cookie_old = self.login(MEMBER_A_EMAIL, PASSWORD_1)
            reset = self.request_reset(cookie_admin_a)
            raw_reset = reset['reset_token']
            self.assertEqual(reset['reset']['tenant_id'], self.tenant_a)
            self.assertEqual(reset['reset']['status'], 'active')
            self.assertIs(reset['reset']['token_plaintext_stored'], False)
            self.assertEqual(
                reset['reset']['token_hash_algorithm'], 'sha256')
            self.assertNotIn(raw_reset, json.dumps(reset['reset']))
            self.assertEqual(
                self.service.pilot_password_resets.verify_reset(
                    raw_reset)['status'],
                'active')
            # Cross-tenant consume is denied generically and does not burn A's
            # still-active token.
            self.assert_fixed_error(
                self.request(
                    'POST', '/api/pilot/password-resets/consume',
                    body={'reset_token': raw_reset}, cookie=cookie_admin_b),
                401, INVALID_RESET_MESSAGE, secrets=(raw_reset,))
            self.assertEqual(
                self.service.pilot_password_resets.verify_reset(
                    raw_reset)['status'],
                'active')
            status, consumed, _headers, _raw = self.request(
                'POST', '/api/pilot/password-resets/consume',
                body={'reset_token': raw_reset}, cookie=cookie_admin_a)
            self.assertEqual(status, 200, consumed)
            self.assertEqual(consumed['reset']['status'], 'consumed')
            self.assertEqual(consumed['reset']['tenant_id'], self.tenant_a)
            self.assertNotIn(raw_reset, json.dumps(consumed))
            self.assert_delivery_flags(consumed, reset=True)
            self.assert_fixed_error(
                self.request(
                    'POST', '/api/pilot/password-resets/consume',
                    body={'reset_token': raw_reset}, cookie=cookie_admin_a),
                401, INVALID_RESET_MESSAGE, secrets=(raw_reset,))
            self.assert_fixed_error(
                self.request(
                    'POST', '/api/pilot/password-resets/consume',
                    body={'reset_token': 'atpr_' + '0' * 24 + '.' + 'A' * 43},
                    cookie=cookie_admin_a),
                401, INVALID_RESET_MESSAGE)
            # The consume route only consumes the registry token; password
            # change + session revocation is the separate auth-store API.
            status, payload, _headers, _raw = self.request(
                'GET', '/api/pilot/session', cookie=cookie_old)
            self.assertEqual(status, 200, payload)
            result = self.service.auth.reset_password(
                self.tenant_a, MEMBER_A_EMAIL, PASSWORD_2)
            self.assertEqual(result['status'], 'password_reset')
            self.assertEqual(result['tenant_id'], self.tenant_a)
            self.assertEqual(result['email'], MEMBER_A_EMAIL)
            self.assertGreaterEqual(result['sessions_revoked'], 1)
            self.assert_fixed_error(
                self.request(
                    'GET', '/api/pilot/session', cookie=cookie_old),
                401, 'Sign in with a pilot account to continue.')
            self.assert_fixed_error(
                self.request(
                    'POST', '/api/pilot/login',
                    body={'email': MEMBER_A_EMAIL, 'password': PASSWORD_1},
                    cookie=''),
                401, 'Invalid email or password',
                secrets=(PASSWORD_1, PASSWORD_2))
            cookie_new = self.login(MEMBER_A_EMAIL, PASSWORD_2)
            self.assertNotEqual(cookie_new, cookie_old)
            status, payload, _headers, _raw = self.request(
                'GET', '/api/pilot/session', cookie=cookie_new)
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload['principal']['email'], MEMBER_A_EMAIL)
            self.assertEqual(payload['principal']['role'], 'member')
            with self.assertRaises(AuthError) as denied:
                self.service.auth.reset_password(
                    self.tenant_b, MEMBER_A_EMAIL, PASSWORD_CROSS_TENANT)
            self.assertEqual(str(denied.exception), 'User not found')
            status, payload, _headers, _raw = self.request(
                'GET', '/api/pilot/session', cookie=cookie_new)
            self.assertEqual(status, 200, payload)
            status, audit_payload, _headers, _raw = self.request(
                'GET', '/api/pilot/audit', cookie=cookie_admin_a)
            self.assertEqual(status, 200, audit_payload)
        secrets = (
            self.provision_a['one_time_credential'], raw_reset, PASSWORD_1,
            PASSWORD_2, PASSWORD_CROSS_TENANT, TOKEN, self.service.csrf)
        self.assert_no_secrets(logs.getvalue(), secrets)
        reset_dump = self.table_dump(self.pilot_path, 'pilot_password_resets')
        self.assertNotIn(raw_reset, reset_dump)
        self.assertIn(
            hashlib.sha256(raw_reset.encode('utf-8')).hexdigest(),
            reset_dump)
        self.assertNotIn(
            raw_reset,
            self.table_dump(self.pilot_path, 'pilot_password_reset_events'))
        self.assert_no_secrets(json.dumps(audit_payload), secrets)
        self.assert_no_secrets(
            self.table_dump(self.auth_path, 'users'), secrets)
        self.assert_no_secrets(
            self.table_dump(self.auth_path, 'auth_audit'), secrets)
        self.assert_no_secrets(
            self.table_dump(self.pilot_path, 'pilot_audit'), secrets)

    def test_mfa_enrol_confirm_verify_and_cross_tenant_isolation(self):
        logs = io.StringIO()
        with redirect_stderr(logs):
            cookie_admin = self.login(
                ADMIN_A_EMAIL, self.provision_a['one_time_credential'])
            member_uid = self.service.auth.create_user(
                self.tenant_a, MEMBER_A_EMAIL, PASSWORD_1, 'member')
            cookie_member = self.login(MEMBER_A_EMAIL, PASSWORD_1)
            store = self.mfa_store()
            enrolled = store.enrol(
                self.tenant_a, member_uid, actor=ADMIN_A_EMAIL, at=BASE)
            self.assertEqual(set(enrolled), {'secret', 'enrolment'})
            secret = enrolled['secret']
            self.assertEqual(secret, SYNTHETIC_TOTP_SECRET)
            self.assertRegex(secret, r'^[A-Z2-7]{16,}$')
            enrolment = enrolled['enrolment']
            self.assertEqual(enrolment['status'], 'pending')
            self.assertIs(enrolment['is_pending'], True)
            self.assertIs(enrolment['is_active'], False)
            self.assertIs(enrolment['secret_material_included'], False)
            self.assertEqual(enrolment['secret_storage'], 'private_sqlite')
            self.assertEqual(enrolment['tenant_id'], self.tenant_a)
            self.assertEqual(enrolment['user_id'], member_uid)
            self.assertNotIn(secret, json.dumps(enrolment))
            confirmation_code = mfa.totp_code(secret, BASE)
            confirmed = store.confirm_enrolment(
                self.tenant_a, member_uid, confirmation_code,
                actor=MEMBER_A_EMAIL, at=BASE)
            self.assertEqual(set(confirmed), {'enrolment', 'recovery_codes'})
            active = confirmed['enrolment']
            self.assertEqual(active['status'], 'active')
            self.assertIs(active['is_active'], True)
            self.assertEqual(active['recovery_codes_remaining'], 10)
            self.assertNotIn(secret, json.dumps(active))
            codes = confirmed['recovery_codes']
            self.assertEqual(len(codes), 10)
            self.assertEqual(len(set(codes)), 10)
            for code in codes:
                self.assertRegex(code, RECOVERY_CODE_RE)
                self.assertNotIn(code, json.dumps(active))
            verify_code = mfa.totp_code(secret, BASE + STEP)
            verified = store.verify_totp(
                self.tenant_a, member_uid, verify_code,
                at=BASE + STEP, actor=MEMBER_A_EMAIL)
            self.assertEqual(verified['status'], 'active')
            self.assertGreater(verified['revision'], active['revision'])
            with self.assertRaises(mfa.MFATOTPVerificationError) as replay:
                store.verify_totp(
                    self.tenant_a, member_uid, verify_code,
                    at=BASE + STEP, actor=MEMBER_A_EMAIL)
            self.assertEqual(
                str(replay.exception), mfa.INVALID_CODE_MESSAGE)
            with self.assertRaises(mfa.MFATOTPVerificationError) as wrong:
                store.verify_totp(
                    self.tenant_a, member_uid, '000000',
                    at=BASE + 2 * STEP, actor=MEMBER_A_EMAIL)
            self.assertEqual(str(wrong.exception), mfa.INVALID_CODE_MESSAGE)
            # Cross-tenant verification is denied generically and does not
            # consume the legitimate tenant's recovery code.
            other_code = mfa.totp_code(secret, BASE + 3 * STEP)
            with self.assertRaises(mfa.MFATOTPVerificationError) as cross:
                store.verify_totp(
                    self.tenant_b, member_uid, other_code,
                    at=BASE + 3 * STEP)
            self.assertEqual(str(cross.exception), mfa.INVALID_CODE_MESSAGE)
            with self.assertRaises(mfa.MFATOTPVerificationError) as cross_rc:
                store.verify_recovery_code(
                    self.tenant_b, member_uid, codes[0], at=BASE + 3 * STEP)
            self.assertEqual(
                str(cross_rc.exception), mfa.INVALID_CODE_MESSAGE)
            self.assertIsNone(store.get_enrolment(self.tenant_b, member_uid))
            self.assertEqual(
                store.list_enrolments(self.tenant_b)['items'], [])
            self.assertEqual(
                store.list_events(self.tenant_b, member_uid), [])
            recovered = store.verify_recovery_code(
                self.tenant_a, member_uid, codes[0], at=BASE + 3 * STEP,
                actor=MEMBER_A_EMAIL)
            self.assertEqual(recovered['status'], 'active')
            self.assertEqual(recovered['recovery_codes_remaining'], 9)
            with self.assertRaises(mfa.MFATOTPVerificationError):
                store.verify_recovery_code(
                    self.tenant_a, member_uid, codes[0],
                    at=BASE + 3 * STEP, actor=MEMBER_A_EMAIL)
            events = store.list_events(self.tenant_a, member_uid)
            self.assertIsInstance(events, list)
            actions = {event['action'] for event in events}
            self.assertTrue({
                'enrolment_started', 'enrolment_confirmed', 'totp_verified',
                'recovery_code_used'} <= actions)
            for event in events:
                self.assertEqual(event['tenant_id'], self.tenant_a)
            self.assertNotIn(secret, json.dumps(events))
            for code in codes:
                self.assertNotIn(code, json.dumps(events))
            # Shared pilot.sqlite3 remains usable by live authenticated routes.
            status, payload, _headers, _raw = self.request(
                'GET', '/api/pilot/session', cookie=cookie_member)
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload['principal']['email'], MEMBER_A_EMAIL)
            status, payload, _headers, _raw = self.request(
                'GET', '/api/pilot/invites', cookie=cookie_admin)
            self.assertEqual(status, 200, payload)
            with sqlite3.connect(str(self.pilot_path)) as db:
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
            for table in ('pilot_invites', 'pilot_password_resets',
                          'pilot_mfa_totp', 'pilot_mfa_recovery_codes',
                          'pilot_mfa_events'):
                self.assertIn(table, tables)
        secrets = (
            self.provision_a['one_time_credential'], PASSWORD_1, secret,
            *codes, TOKEN, self.service.csrf)
        self.assert_no_secrets(logs.getvalue(), secrets)
        mfa_events = self.table_dump(self.pilot_path, 'pilot_mfa_events')
        self.assertNotIn(secret, mfa_events)
        for code in codes:
            self.assertNotIn(code, mfa_events)
        recovery_dump = self.table_dump(
            self.pilot_path, 'pilot_mfa_recovery_codes')
        for code in codes:
            self.assertNotIn(code, recovery_dump)

    def test_full_onboarding_sequence_access_and_cross_tenant_denial(self):
        logs = io.StringIO()
        with redirect_stderr(logs):
            cookie_admin_a = self.login(
                ADMIN_A_EMAIL, self.provision_a['one_time_credential'])
            cookie_admin_b = self.login(
                ADMIN_B_EMAIL, self.provision_b['one_time_credential'])
            created = self.create_invite(cookie_admin_a)
            raw_invite = created['invite_token']
            invite_id = created['invite']['invite_id']
            accepted = self.service.pilot_invites.accept_invite(
                raw_invite, actor='synthetic-a466-accept', at=BASE)
            self.assertEqual(accepted['status'], 'accepted')
            member_uid = self.service.auth.create_user(
                self.tenant_a, MEMBER_A_EMAIL, PASSWORD_1,
                accepted['role'])
            cookie_old = self.login(MEMBER_A_EMAIL, PASSWORD_1)
            reset = self.request_reset(cookie_admin_a)
            raw_reset = reset['reset_token']
            self.assert_fixed_error(
                self.request(
                    'POST', '/api/pilot/password-resets/consume',
                    body={'reset_token': raw_reset}, cookie=cookie_admin_b),
                401, INVALID_RESET_MESSAGE, secrets=(raw_reset,))
            status, consumed, _headers, _raw = self.request(
                'POST', '/api/pilot/password-resets/consume',
                body={'reset_token': raw_reset}, cookie=cookie_admin_a)
            self.assertEqual(status, 200, consumed)
            self.service.auth.reset_password(
                self.tenant_a, MEMBER_A_EMAIL, PASSWORD_2)
            self.assert_fixed_error(
                self.request(
                    'GET', '/api/pilot/session', cookie=cookie_old),
                401, 'Sign in with a pilot account to continue.')
            cookie_member = self.login(MEMBER_A_EMAIL, PASSWORD_2)
            store = self.mfa_store()
            enrolled = store.enrol(
                self.tenant_a, member_uid, actor=ADMIN_A_EMAIL, at=BASE)
            mfa_secret = enrolled['secret']
            confirmed = store.confirm_enrolment(
                self.tenant_a, member_uid,
                mfa.totp_code(mfa_secret, BASE),
                actor=MEMBER_A_EMAIL, at=BASE)
            recovery_codes = confirmed['recovery_codes']
            verified = store.verify_totp(
                self.tenant_a, member_uid,
                mfa.totp_code(mfa_secret, BASE + STEP),
                at=BASE + STEP, actor=MEMBER_A_EMAIL)
            self.assertEqual(verified['status'], 'active')
            self.assertEqual(
                store.get_enrolment(self.tenant_a, member_uid)['status'],
                'active')
            # Authenticated member route access with spoofed tenant/actor
            # fields: server scope and actor come from the session principal.
            measured_at = BASE.isoformat()
            body = {
                'site_id': SITE_ID,
                'measured_at': measured_at,
                'tank_capacity_l': 500000,
                'fuel_level_l': 185000,
                'burn_lph': 4200,
                'reserve_l': 50000,
                'tenant_id': self.tenant_b,
                'actor': ADMIN_B_EMAIL,
            }
            status, added, _headers, _raw = self.request(
                'POST', '/api/pilot/readings', body=body,
                cookie=cookie_member)
            self.assertEqual(status, 201, added)
            reading = added['reading']
            reading_id = reading['id']
            self.assertEqual(reading['tenant_id'], self.tenant_a)
            self.assertEqual(reading['actor'], MEMBER_A_EMAIL)
            self.assertEqual(reading['site_id'], SITE_ID)
            status, own_reading, _headers, _raw = self.request(
                'GET', f'/api/pilot/readings/{reading_id}',
                cookie=cookie_member)
            self.assertEqual(status, 200, own_reading)
            self.assertEqual(own_reading['id'], reading_id)
            self.assertEqual(own_reading['tenant_id'], self.tenant_a)
            status, sites, _headers, _raw = self.request(
                'GET', '/api/pilot/sites', cookie=cookie_member)
            self.assertEqual(status, 200, sites)
            self.assertEqual(sites['count'], 1)
            self.assertIn(SITE_ID, json.dumps(sites))
            status, runway, _headers, _raw = self.request(
                'GET', f'/api/pilot/sites/{SITE_ID}/runway',
                cookie=cookie_member)
            self.assertEqual(status, 200, runway)
            self.assertEqual(runway['tenant_id'], self.tenant_a)
            self.assertEqual(runway['site_id'], SITE_ID)
            status, csv_body, csv_headers, _raw = self.request(
                'GET', f'/api/pilot/export.csv?site_id={SITE_ID}',
                cookie=cookie_member)
            self.assertEqual(status, 200)
            self.assertTrue(
                (csv_headers.get('Content-Type') or '').startswith(
                    'text/csv'))
            self.assertIn(SITE_ID, csv_body.decode('utf-8'))
            # Cross-tenant denial and missing-vs-foreign indistinguishability.
            b_foreign = self.request(
                'GET', f'/api/pilot/readings/{reading_id}',
                cookie=cookie_admin_b)
            self.assert_fixed_error(
                b_foreign, 404, 'Reading not found', secrets=(reading_id,))
            a_missing = self.request(
                'GET', '/api/pilot/readings/missing-a466-reading',
                cookie=cookie_admin_a)
            self.assert_fixed_error(a_missing, 404, 'Reading not found')
            self.assertEqual(b_foreign[1]['error'], a_missing[1]['error'])
            self.assertEqual(set(b_foreign[1]), set(a_missing[1]))
            self.assert_fixed_error(
                self.request(
                    'GET', f'/api/pilot/sites/{SITE_ID}/runway',
                    cookie=cookie_admin_b),
                404, 'No ingested readings for this site')
            self.assert_fixed_error(
                self.request(
                    'GET', f'/api/pilot/export.csv?site_id={SITE_ID}',
                    cookie=cookie_admin_b),
                404, 'No ingested readings found for export')
            status, listing_b, _headers, _raw = self.request(
                'GET', '/api/pilot/invites', cookie=cookie_admin_b)
            self.assertEqual(status, 200, listing_b)
            self.assertEqual(listing_b['items'], [])
            self.assertEqual(listing_b['count'], 0)
            self.assertNotIn(invite_id, json.dumps(listing_b))
            for action in ('resend', 'revoke'):
                self.assert_fixed_error(
                    self.request(
                        'POST', f'/api/pilot/invites/{invite_id}/{action}',
                        body={}, cookie=cookie_admin_b),
                    404, 'Invite not found')
            with self.assertRaises(AuthError) as cross_reset:
                self.service.auth.reset_password(
                    self.tenant_b, MEMBER_A_EMAIL, PASSWORD_CROSS_TENANT)
            self.assertEqual(str(cross_reset.exception), 'User not found')
            with self.assertRaises(mfa.MFATOTPVerificationError):
                store.verify_totp(
                    self.tenant_b, member_uid,
                    mfa.totp_code(mfa_secret, BASE + 2 * STEP),
                    at=BASE + 2 * STEP)
            self.assertIsNone(store.get_enrolment(self.tenant_b, member_uid))
            status, session_b, _headers, _raw = self.request(
                'GET', '/api/pilot/session', cookie=cookie_admin_b)
            self.assertEqual(status, 200, session_b)
            self.assertEqual(
                session_b['principal']['tenant_id'], self.tenant_b)
            status, audit_b, _headers, _raw = self.request(
                'GET', '/api/pilot/audit', cookie=cookie_admin_b)
            self.assertEqual(status, 200, audit_b)
            for entry in audit_b.get('auth_entries', []):
                self.assertEqual(entry['tenant_id'], self.tenant_b)
            self.assertNotIn(MEMBER_A_EMAIL, json.dumps(audit_b))
            status, audit_a, _headers, _raw = self.request(
                'GET', '/api/pilot/audit', cookie=cookie_admin_a)
            self.assertEqual(status, 200, audit_a)
            for entry in audit_a.get('auth_entries', []):
                self.assertEqual(entry['tenant_id'], self.tenant_a)
            self.assertNotIn(ADMIN_B_EMAIL, json.dumps(audit_a))
            self.assertNotIn('No ingested readings', json.dumps(audit_a))
        secrets = (
            self.provision_a['one_time_credential'],
            self.provision_b['one_time_credential'],
            raw_invite, raw_reset, PASSWORD_1, PASSWORD_2,
            PASSWORD_CROSS_TENANT, mfa_secret, *recovery_codes,
            TOKEN, self.service.csrf)
        self.assert_no_secrets(logs.getvalue(), secrets)
        self.assert_no_secrets(json.dumps(audit_a), secrets)
        self.assert_no_secrets(json.dumps(audit_b), secrets)
        for table in ('pilot_invites', 'pilot_invite_events'):
            dump = self.table_dump(self.pilot_path, table)
            self.assertNotIn(raw_invite, dump)
            self.assertNotIn(raw_reset, dump)
        for table in ('pilot_password_resets', 'pilot_password_reset_events'):
            dump = self.table_dump(self.pilot_path, table)
            self.assertNotIn(raw_reset, dump)
            self.assertNotIn(raw_invite, dump)
        self.assert_no_secrets(
            self.table_dump(self.pilot_path, 'pilot_audit'), secrets)
        self.assert_no_secrets(
            self.table_dump(self.auth_path, 'auth_audit'), secrets)
        self.assert_no_secrets(
            self.table_dump(self.pilot_path, 'tenant_audit_log'), secrets)
        self.assert_no_secrets(
            self.table_dump(self.auth_path, 'users'), secrets)
        mfa_events = self.table_dump(self.pilot_path, 'pilot_mfa_events')
        self.assertNotIn(mfa_secret, mfa_events)
        for code in recovery_codes:
            self.assertNotIn(code, mfa_events)
        self.assertNotIn(
            mfa_secret,
            json.dumps(store.get_enrolment(self.tenant_a, member_uid)))
        self.assertNotIn(
            mfa_secret,
            json.dumps(store.list_events(self.tenant_a, member_uid)))


if __name__ == '__main__':
    unittest.main()

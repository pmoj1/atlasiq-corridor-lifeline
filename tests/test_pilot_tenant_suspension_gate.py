"""A491 pilot-gate proof: tenant suspension and access revocation.

BACKEND/TESTS ONLY, synthetic temp SQLite + loopback HTTP only. **NOT YET
READY FOR PILOTS** retained.

Audit first (existing tenant status/suspension handling):
- ``pilot_tenant_provisioning.py`` (A296) owns ``tenant_access_state``
  (``active``/``disabled``) plus ``TenantProvisioner.disable_tenant`` /
  ``enable_tenant``. Disable marks the state ``disabled``, disables every
  currently active tenant user through ``TenantAuthStore.disable_user``
  (revoking sessions), and records auto-disabled users for restore.
  ``TenantProvisioner.authenticate`` has a module-level disabled-tenant guard,
  but ``MiningService.pilot_login`` / HTTP routes use ``TenantAuthStore``
  directly through ``CredentialRotationStore.authenticate``.
- ``pilot_api_keys.py`` (A311) and ``pilot_invitations.py`` (A316) already
  consult optional ``tenant_access_state``; ``tenant_auth.py`` did not.
- Gap proven failing-first: after disabling tenant A, if an operator manually
  re-enabled one of its users or created a new user in the disabled tenant,
  ``TenantAuthStore.authenticate`` succeeded and the pilot HTTP login minted a
  session (200) / allowed pilot reads and writes, and
  ``TenantAuthStore.resolve_session`` / ``require_tenant`` accepted the tenant.
  Disabled tenant state was not enforced centrally in the auth store.
- Smallest backend fix in implicated ``corridor_lifeline/tenant_auth.py``:
  optional ``tenant_access_state`` lookup (legacy databases without the table
  stay active; storage errors fail closed) enforced in ``create_user``,
  ``authenticate``, ``resolve_session``, ``require_tenant`` and the emailed
  code issuance/verification paths (``resend_email_confirmation``,
  ``request_password_reset_code``, ``_issue_code_locked``,
  ``_check_code_locked``). Disabled tenants now fail closed with fixed generic
  secret-free auth errors; reactivation restores the stored users.

Synthetic fixtures only; no real people, emails, secrets, provider calls,
deployment, package installs or buyer contact.
"""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_tenant_provisioning import TenantProvisioner
from corridor_lifeline.tenant_auth import AuthError, TenantAuthStore

ACCESS_TOKEN = 'r' * 32
EMAIL_A = 'synthetic.a491.alpha@example.invalid'
EMAIL_B = 'synthetic.a491.bravo@example.invalid'
PASSWORD_A = 'synthetic-a491-alpha-password-1'
PASSWORD_B = 'synthetic-a491-bravo-password-2'
SITE_A = 'synthetic-a491-alpha-site'
SITE_B = 'synthetic-a491-bravo-site'
PROTECTED_MESSAGE = 'Sign in with a pilot account to continue.'


class _MailCapture:
    def __init__(self):
        self.messages = []

    def send_code(self, *, to_email, code, purpose, expires_at):
        self.messages.append({
            'to_email': to_email, 'code': code, 'purpose': purpose,
            'expires_at': expires_at,
        })

    def take(self, purpose):
        matches = [item for item in self.messages
                   if item['purpose'] == purpose]
        if not matches:
            raise AssertionError(f'no {purpose} code captured')
        item = matches[-1]
        self.messages.remove(item)
        return item


class PilotTenantSuspensionGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name)
        self.service = MiningService(str(self.data_dir), ACCESS_TOKEN,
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
        self.tenant_a = self.service.auth.create_tenant(
            'Synthetic A491 Alpha Operator')
        self.tenant_b = self.service.auth.create_tenant(
            'Synthetic A491 Bravo Operator')
        self.service.auth.create_user(self.tenant_a, EMAIL_A, PASSWORD_A,
                                      'admin')
        self.service.auth.create_user(self.tenant_b, EMAIL_B, PASSWORD_B,
                                      'admin')
        self.cookie_a = self._login(EMAIL_A, PASSWORD_A, self.tenant_a)
        self.cookie_b = self._login(EMAIL_B, PASSWORD_B, self.tenant_b)
        self.token_a = self.cookie_a.split('=', 1)[1]
        self.principal_a = self.service.auth.resolve_session(self.token_a)
        self.measured = (
            datetime.now(timezone.utc) - timedelta(minutes=10)
        ).replace(microsecond=0).isoformat()
        self._seed_reading(self.tenant_a, EMAIL_A, SITE_A, 185000)
        self._seed_reading(self.tenant_b, EMAIL_B, SITE_B, 220000)

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def _request(self, method, path, *, cookie='', body=None):
        headers = {
            'Host': self.host,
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
        request = Request(self.base + path, data=data, headers=headers,
                          method=method)
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        raw = response.read().decode('utf-8')
        if 'json' in (response.headers.get('Content-Type') or ''):
            payload = json.loads(raw)
        else:
            payload = raw
        return response.status, payload, response.headers, raw

    def _login(self, email, password, expected_tenant):
        status, payload, headers, _raw = self._request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password})
        self.assertEqual(status, 200, payload.get('error'))
        self.assertEqual(payload['principal']['tenant_id'], expected_tenant)
        return headers['Set-Cookie'].split(';', 1)[0]

    def _seed_reading(self, tenant, email, site_id, level):
        self.service.pilot_store.insert_readings(
            tenant, [{
                'site_id': site_id, 'measured_at': self.measured,
                'tank_capacity_l': 500000, 'fuel_level_l': level,
                'burn_lph': 4200, 'reserve_l': 50000,
            }], actor=email, source='manual')

    def _reading_body(self, site_id):
        return {
            'site_id': site_id, 'measured_at': self.measured,
            'tank_capacity_l': 500000, 'fuel_level_l': 175000,
            'burn_lph': 4200, 'reserve_l': 50000,
        }

    def _disable(self, tenant_id):
        with TenantProvisioner(self.data_dir, auth_iterations=1000) as prov:
            return prov.disable_tenant(tenant_id)

    def _enable(self, tenant_id):
        with TenantProvisioner(self.data_dir, auth_iterations=1000) as prov:
            return prov.enable_tenant(tenant_id)

    def _tenant_status(self, tenant_id):
        with TenantProvisioner(self.data_dir, auth_iterations=1000) as prov:
            return prov.tenant_status(tenant_id)

    def _assert_no_secrets(self, payload, headers, raw):
        text = raw + json.dumps(payload, sort_keys=True)
        for marker in (PASSWORD_A, PASSWORD_B, self.token_a,
                       self.cookie_b.split('=', 1)[1], self.service.csrf):
            self.assertNotIn(marker, text)
        self.assertNotIn('Set-Cookie', headers)

    def _unrevoke_session(self, token):
        path = self.data_dir / 'auth.sqlite3'
        with sqlite3.connect(str(path)) as connection:
            connection.execute(
                'UPDATE sessions SET revoked=0 WHERE token_hash=?',
                (sha256(token.encode()).hexdigest(),))
            connection.commit()

    def test_disabled_tenant_denies_existing_sessions_and_login_other_tenant_ok(self):
        result = self._disable(self.tenant_a)
        self.assertEqual(result['status'], 'disabled')
        self.assertEqual(result['users_disabled'], 1)
        self.assertGreaterEqual(result['sessions_revoked'], 1)
        self.assertEqual(self._tenant_status(self.tenant_a), 'disabled')

        # Pre-suspension pilot session can no longer read or write pilot data.
        for method, path, body in (
                ('GET', '/api/pilot/session', None),
                ('GET', '/api/pilot/readings', None),
                ('GET', '/api/pilot/export.csv', None),
                ('POST', '/api/pilot/readings',
                 self._reading_body('synthetic-a491-blocked')),
        ):
            with self.subTest(method=method, path=path):
                status, payload, headers, raw = self._request(
                    method, path, cookie=self.cookie_a, body=body)
                self.assertEqual(status, 401, payload)
                self.assertEqual(payload['error'], PROTECTED_MESSAGE)
                self._assert_no_secrets(payload, headers, raw)
        self.assertEqual(len(self.service.pilot_store.list_readings(
            self.tenant_a)), 1)

        # Correct credentials cannot mint a new session; fixed generic error.
        status, payload, headers, raw = self._request(
            'POST', '/api/pilot/login',
            body={'email': EMAIL_A, 'password': PASSWORD_A})
        self.assertEqual(status, 401, payload)
        self.assertEqual(payload['error'], 'Invalid email or password')
        self._assert_no_secrets(payload, headers, raw)
        with self.assertRaises(AuthError) as raised:
            self.service.auth.authenticate(EMAIL_A, PASSWORD_A)
        self.assertEqual(str(raised.exception), 'Invalid email or password')

        # Active other tenant is unaffected for reads, writes and login.
        status, session_b, headers, raw = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_b)
        self.assertEqual(status, 200, session_b)
        self.assertEqual(session_b['principal']['tenant_id'], self.tenant_b)
        self._assert_no_secrets(session_b, headers, raw)
        status, created_b, _h, _raw = self._request(
            'POST', '/api/pilot/readings',
            body=self._reading_body('synthetic-a491-bravo-new'),
            cookie=self.cookie_b)
        self.assertEqual(status, 201, created_b)
        self.assertEqual(created_b['reading']['tenant_id'], self.tenant_b)
        status, login_b, headers_b, _raw = self._request(
            'POST', '/api/pilot/login',
            body={'email': EMAIL_B, 'password': PASSWORD_B})
        self.assertEqual(status, 200, login_b)
        self.assertIn('Set-Cookie', headers_b)
        self.assertEqual(len(self.service.pilot_store.list_readings(
            self.tenant_b)), 2)

    def test_reactivation_restores_access_and_old_session_stays_revoked(self):
        self._disable(self.tenant_a)
        enabled = self._enable(self.tenant_a)
        self.assertEqual(enabled['status'], 'active')
        self.assertEqual(enabled['users_enabled'], 1)
        self.assertEqual(self._tenant_status(self.tenant_a), 'active')

        # Old pre-suspension session remains revoked after reactivation.
        status, payload, headers, raw = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 401, payload)
        self.assertEqual(payload['error'], PROTECTED_MESSAGE)
        self._assert_no_secrets(payload, headers, raw)
        # Fresh login works again and can read own tenant data.
        fresh_cookie = self._login(EMAIL_A, PASSWORD_A, self.tenant_a)
        status, session_a, _h, _raw = self._request(
            'GET', '/api/pilot/session', cookie=fresh_cookie)
        self.assertEqual(status, 200, session_a)
        self.assertEqual(session_a['principal']['tenant_id'], self.tenant_a)
        status, readings_a, _h, _raw = self._request(
            'GET', '/api/pilot/readings', cookie=fresh_cookie)
        self.assertEqual(status, 200, readings_a)
        self.assertEqual(len(readings_a['items']), 1)
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in readings_a['items']))
        # Other tenant remains active throughout.
        status, session_b, _h, _raw = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_b)
        self.assertEqual(status, 200, session_b)
        self.assertEqual(session_b['principal']['tenant_id'], self.tenant_b)

    def test_disabled_tenant_blocks_manual_reenable_new_users_and_residual_sessions(self):
        self._disable(self.tenant_a)
        # Operator manually re-enables the existing user while tenant disabled.
        outcome = self.service.auth.enable_user(self.tenant_a, EMAIL_A)
        self.assertEqual(outcome['status'], 'enabled')
        self.assertEqual(self._tenant_status(self.tenant_a), 'disabled')
        # Login still fails generic; no session minted.
        status, payload, headers, raw = self._request(
            'POST', '/api/pilot/login',
            body={'email': EMAIL_A, 'password': PASSWORD_A})
        self.assertEqual(status, 401, payload)
        self.assertEqual(payload['error'], 'Invalid email or password')
        self._assert_no_secrets(payload, headers, raw)
        with self.assertRaises(AuthError) as raised:
            self.service.auth.authenticate(EMAIL_A, PASSWORD_A)
        self.assertEqual(str(raised.exception), 'Invalid email or password')
        # Even a residual/unrevoked session row is denied at resolve_session.
        self._unrevoke_session(self.token_a)
        with self.assertRaises(AuthError) as raised:
            self.service.auth.resolve_session(self.token_a)
        self.assertEqual(str(raised.exception), 'Session expired or revoked')
        status, payload, headers, raw = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 401, payload)
        self.assertEqual(payload['error'], PROTECTED_MESSAGE)
        self._assert_no_secrets(payload, headers, raw)
        # Service-level tenant guard rejects the stale principal and writes.
        with self.assertRaises(AuthError) as raised:
            self.service.pilot_add_reading(
                self.principal_a, self._reading_body('synthetic-a491-residual'))
        self.assertEqual(str(raised.exception), 'Not found')
        with self.assertRaises(AuthError):
            self.service.pilot_list_readings(self.principal_a)
        self.assertEqual(len(self.service.pilot_store.list_readings(
            self.tenant_a)), 1)
        # New users cannot be created in a disabled tenant.
        with self.assertRaises(AuthError) as raised:
            self.service.auth.create_user(
                self.tenant_a, 'synthetic.a491.new@example.invalid',
                'synthetic-a491-new-password-1', 'member')
        self.assertEqual(str(raised.exception), 'Tenant is not active')
        self.assertEqual(self._tenant_status(self.tenant_a), 'disabled')
        # Other tenant remains unaffected.
        status, session_b, _h, _raw = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_b)
        self.assertEqual(status, 200, session_b)
        self.assertEqual(session_b['principal']['tenant_id'], self.tenant_b)

    def test_suspended_tenant_cannot_mint_or_use_password_reset_and_email_codes(self):
        code_dir = self.data_dir / 'codeflow'
        code_dir.mkdir(mode=0o700)
        sender = _MailCapture()
        store = TenantAuthStore(str(code_dir / 'auth.sqlite3'),
                                iterations=1000, mail_sender=sender)
        self.addCleanup(store.close)
        verified_email = 'synthetic.a491.verified@example.invalid'
        verified_password = 'synthetic-a491-verified-password-1'
        unverified_email = 'synthetic.a491.unverified@example.invalid'
        unverified_password = 'synthetic-a491-unverified-password-1'
        tenant = store.create_tenant('Synthetic A491 Code Tenant')
        store.create_user(tenant, verified_email, verified_password, 'admin')
        store.create_user(tenant, unverified_email, unverified_password,
                          'admin', email_verified=False)
        self.assertEqual(store.request_password_reset_code(
            verified_email), {'status': 'code_sent',
                              'code_expires_in_seconds': 600})
        reset_code = sender.take('password_reset')['code']
        self.assertEqual(store.resend_email_confirmation(
            unverified_email, tenant_id=tenant),
            {'status': 'code_sent', 'code_expires_in_seconds': 600})
        confirm_code = sender.take('email_confirmation')['code']

        with TenantProvisioner(code_dir, auth_iterations=1000) as prov:
            self.assertEqual(prov.disable_tenant(tenant)['status'], 'disabled')
        # Simulate operator manual re-enable bypass while tenant stays disabled.
        self.assertEqual(store.enable_user(tenant, verified_email)['status'],
                         'enabled')
        self.assertEqual(store.enable_user(tenant, unverified_email)['status'],
                         'enabled')
        new_password = 'synthetic-a491-replacement-password-2'
        with self.assertRaises(AuthError) as raised:
            store.confirm_password_reset_code(
                verified_email, reset_code, new_password)
        self.assertEqual(str(raised.exception),
                         'Invalid or expired password reset code')
        with self.assertRaises(AuthError) as raised:
            store.verify_email_code(unverified_email, confirm_code)
        self.assertEqual(str(raised.exception),
                         'Invalid or expired verification code')
        # No new password-reset or email-confirmation tokens/codes are issued.
        before = len(sender.messages)
        self.assertEqual(store.request_password_reset_code(
            verified_email), {'status': 'code_sent',
                              'code_expires_in_seconds': 600})
        self.assertEqual(store.resend_email_confirmation(
            unverified_email, tenant_id=tenant),
            {'status': 'code_sent', 'code_expires_in_seconds': 600})
        self.assertEqual(len(sender.messages), before)
        # Confirm no reset password was applied: after reactivation old works.
        with TenantProvisioner(code_dir, auth_iterations=1000) as prov:
            self.assertEqual(prov.enable_tenant(tenant)['status'], 'active')
        token, principal = store.authenticate(verified_email, verified_password)
        self.assertEqual(principal['tenant_id'], tenant)
        self.assertTrue(token)
        with self.assertRaises(AuthError):
            store.authenticate(verified_email, new_password)


if __name__ == '__main__':
    unittest.main()

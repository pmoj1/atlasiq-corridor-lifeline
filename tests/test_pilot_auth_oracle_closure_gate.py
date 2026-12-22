"""A572 gate for A566 residual auth reset-code oracle and legacy invite throttle.

Synthetic temp private SQLite + injected clocks only; no real accounts,
emails, tokens, customers, secrets, network, provider or LLM calls.

Audit result (read-only first):
- ``tenant_auth.TenantAuthStore.request_password_reset_code`` already has
  per-existing-user cooldown/window/attempt limits (60s, 3/900s, 5 wrong code
  attempts), but existing vs non-existing accounts still produce a distinct
  throttle response (existing second request 429 vs unknown 200). Existing
  ``tests/test_pilot_login_throttling_gate.py`` (A477) explicitly asserts that
  old differential and is outside this lane's allowed files; fixing it would
  require widening scope to edit/update that existing test. Per assignment
  guardrail, this gate therefore proves the ACTUAL current behaviour honestly
  and DONE records the residual as a follow-up rather than widening scope.
- ``pilot_invitations.TenantInvitationStore`` legacy invite verify/accept
  already returned generic single-use errors but had no failed-guess throttle;
  this lane adds the minimal 60s/20-failure fixed throttle with fixed generic
  error, injected clock, valid own/other-tenant tokens unaffected, and zero
  DB/event mutation on failures.
**NOT YET READY FOR PILOTS** retained.
"""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_invitations
from corridor_lifeline.pilot_invitations import (
    InvitationAuthError,
    InvitationRateLimitError,
    TenantInvitationStore,
)
from corridor_lifeline.tenant_auth import (
    AuthError,
    MailSender,
    TenantAuthStore,
    dispatch_auth_route,
)

T0 = 1_700_000_000.0
EMAIL_A = 'synthetic.a572.alpha@example.invalid'
EMAIL_B = 'synthetic.a572.bravo@example.invalid'
EMAIL_UNKNOWN = 'synthetic.a572.missing@example.invalid'
PASSWORD_A = 'Synthetic-a572-alpha-pass-1'
PASSWORD_B = 'Synthetic-a572-bravo-pass-2'
NEW_PASSWORD_A = 'Synthetic-a572-alpha-new-3'
NEW_PASSWORD_B = 'Synthetic-a572-bravo-new-4'
UNKNOWN_INVITE = 'atli_inv_' + '0' * 24 + '.' + 'A' * 43


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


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


class AuthOracleClosureGateTests(unittest.TestCase):
    def assert_secret_free(self, value, *markers):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        for marker in markers:
            if marker:
                self.assertNotIn(str(marker), text)

    def test_reset_code_actual_oracle_behaviour_and_valid_tenant_codes(self):
        # Honest actual-behaviour proof for the reset-code path left untouched
        # because A477's existing gate pins the old differential outside the
        # allowed A572 files (see module docstring and DONE).
        with tempfile.TemporaryDirectory(prefix='a572-reset-') as tmp:
            root = Path(tmp)
            auth_path = root / 'auth.sqlite3'
            clock = FakeClock(T0)
            sender = FakeMailSender()
            store = TenantAuthStore(
                str(auth_path), iterations=1000, now=lambda: clock.value)
            self.addCleanup(store.close)
            tenant_a = store.create_tenant('Synthetic A572 Alpha')
            tenant_b = store.create_tenant('Synthetic A572 Bravo')
            store.create_user(tenant_a, EMAIL_A, PASSWORD_A, 'admin')
            store.create_user(tenant_b, EMAIL_B, PASSWORD_B, 'admin')

            def request(email):
                return dispatch_auth_route(
                    store, 'POST', '/api/auth/password-reset/request',
                    {'email': email}, mail_sender=sender)

            status_a1, body_a1 = request(EMAIL_A)
            status_b1, body_b1 = request(EMAIL_B)
            status_u1, body_u1 = request(EMAIL_UNKNOWN)
            generic_body = {
                'status': 'code_sent',
                'code_expires_in_seconds': 600,
            }
            self.assertEqual((status_a1, body_a1), (200, generic_body))
            self.assertEqual((status_b1, body_b1), (200, generic_body))
            self.assertEqual((status_u1, body_u1), (200, generic_body))
            # First response shape is identical for existing/unknown, and no
            # code/email/password is echoed. Only existing accounts got mail.
            self.assertEqual(len(sender.messages), 2)
            self.assertEqual(
                {item['to_email'] for item in sender.messages},
                {EMAIL_A, EMAIL_B})
            code_a = sender.messages[0]['code']
            code_b = sender.messages[1]['code']
            self.assertRegex(code_a, r'^[0-9]{6}$')
            self.assertRegex(code_b, r'^[0-9]{6}$')
            self.assert_secret_free(
                (body_a1, body_b1, body_u1),
                code_a, code_b, PASSWORD_A, PASSWORD_B)

            # Snapshot committed rows/bytes before second requests.
            rows_before = {}
            connection = sqlite3.connect(str(auth_path))
            try:
                for table in ('auth_codes', 'users', 'auth_audit'):
                    rows_before[table] = connection.execute(
                        f'SELECT * FROM {table} ORDER BY 1').fetchall()
            finally:
                connection.close()
            bytes_before = auth_path.read_bytes()

            # Actual remaining residual: existing account's second immediate
            # request is 429 while unknown's second request stays 200. This is
            # deliberately asserted as actual behaviour, not claimed closed.
            status_a2, body_a2 = request(EMAIL_A)
            status_u2, body_u2 = request(EMAIL_UNKNOWN)
            self.assertEqual(
                (status_a2, body_a2),
                (429, {'error': 'Too many verification code requests; try again later'}))
            self.assertEqual((status_u2, body_u2), (200, generic_body))
            self.assertNotEqual((status_a2, body_a2), (status_u2, body_u2))
            self.assertEqual(len(sender.messages), 2)
            self.assert_secret_free(
                (body_a2, body_u2), code_a, code_b,
                PASSWORD_A, PASSWORD_B, NEW_PASSWORD_A, NEW_PASSWORD_B)
            connection = sqlite3.connect(str(auth_path))
            try:
                for table in ('auth_codes', 'users', 'auth_audit'):
                    self.assertEqual(
                        connection.execute(
                            f'SELECT * FROM {table} ORDER BY 1').fetchall(),
                        rows_before[table])
            finally:
                connection.close()
            self.assertEqual(auth_path.read_bytes(), bytes_before)

            # Valid codes for own and other tenants still work and reset only
            # their own bound account (no code/password/token echo).
            for email, code, new_password, old_password in (
                    (EMAIL_A, code_a, NEW_PASSWORD_A, PASSWORD_A),
                    (EMAIL_B, code_b, NEW_PASSWORD_B, PASSWORD_B)):
                status, body = dispatch_auth_route(
                    store, 'POST', '/api/auth/password-reset/confirm',
                    {'email': email, 'code': code,
                     'new_password': new_password}, mail_sender=sender)
                self.assertEqual(status, 200, body)
                self.assertEqual(body['status'], 'password_reset')
                self.assertEqual(body['email'], email)
                self.assertEqual(body['sessions_revoked'], 0)
                self.assert_secret_free(
                    body, code, new_password, old_password)
                with self.assertRaises(AuthError):
                    store.authenticate(email, old_password)
                token, principal = store.authenticate(email, new_password)
                self.assertTrue(token)
                self.assertEqual(principal['email'], email)
            self.assertIn('password_reset_completed', [
                row['event'] for row in store.audit_for_tenant(tenant_a)])
            self.assertIn('password_reset_completed', [
                row['event'] for row in store.audit_for_tenant(tenant_b)])
            self.assertNotIn(code_a, json.dumps(
                store.audit_for_tenant(tenant_a)))
            self.assertNotIn(code_b, json.dumps(
                store.audit_for_tenant(tenant_b)))
            self.assertTrue(store.verify_audit_chain()['ok'])

    def test_legacy_invite_failed_guess_throttle_generic_and_valid_tokens(self):
        self.assertEqual(pilot_invitations.FAILED_ATTEMPT_LIMIT, 20)
        self.assertEqual(
            pilot_invitations.FAILED_ATTEMPT_WINDOW_SECONDS, 60)
        self.assertEqual(
            pilot_invitations.FAILED_ATTEMPT_RATE_MESSAGE,
            'Too many invitation attempts; wait one minute')
        self.assertEqual(InvitationRateLimitError.status, 429)
        with tempfile.TemporaryDirectory(prefix='a572-invite-') as tmp:
            root = Path(tmp)
            auth_path = root / 'auth.sqlite3'
            clock = FakeClock(T0)
            auth = TenantAuthStore(
                str(auth_path), iterations=1000, now=lambda: clock.value)
            self.addCleanup(auth.close)
            tenant_a = auth.create_tenant('Synthetic A572 Invite Alpha')
            tenant_b = auth.create_tenant('Synthetic A572 Invite Bravo')
            store = TenantInvitationStore(root, now=lambda: clock.value)
            self.addCleanup(store.close)
            invite_a = store.issue_invitation(
                tenant_a, email='a572.invite.a@example.invalid',
                role='member', expires_in_days=1, actor='synthetic-admin-a')
            invite_b = store.issue_invitation(
                tenant_b, email='a572.invite.b@example.invalid',
                role='admin', expires_in_days=1, actor='synthetic-admin-b')
            raw_a = invite_a['invite_token']
            raw_b = invite_b['invite_token']
            rows_a = store.list_invitations(tenant_a)
            rows_b = store.list_invitations(tenant_b)
            bytes_before = auth_path.read_bytes()

            # 20 malformed/unknown/wrong-secret guesses across verify/accept
            # are fixed generic 401 and write no DB/event state.
            bad_tokens = [UNKNOWN_INVITE, 'not-an-invite', None,
                          'atli_inv_' + '0' * 24 + '.short']
            # Also include a valid invite_id with a wrong secret (hash mismatch).
            invite_id_a = invite_a['invitation']['invite_id']
            bad_tokens.append('atli_' + invite_id_a + '.' + 'B' * 43)
            for attempt in range(20):
                token = bad_tokens[attempt % len(bad_tokens)]
                if attempt % 2 == 0:
                    with self.assertRaises(InvitationAuthError) as caught:
                        store.verify_invitation(token)
                else:
                    with self.assertRaises(InvitationAuthError) as caught:
                        store.accept_invitation(token)
                self.assertEqual(
                    str(caught.exception), 'Invalid or expired invitation')
                self.assert_secret_free(
                    str(caught.exception), raw_a, raw_b, str(token))
            self.assertEqual(store.list_invitations(tenant_a), rows_a)
            self.assertEqual(store.list_invitations(tenant_b), rows_b)
            self.assertEqual(auth_path.read_bytes(), bytes_before)

            # 21st failed guess in the 60s window is fixed generic 429.
            for token in (UNKNOWN_INVITE, 'malformed-extra-guess', None):
                with self.assertRaises(
                        InvitationRateLimitError) as caught:
                    store.verify_invitation(token)
                self.assertEqual(
                    str(caught.exception),
                    'Too many invitation attempts; wait one minute')
                self.assertEqual(caught.exception.status, 429)
                self.assert_secret_free(
                    str(caught.exception), raw_a, raw_b, str(token))
            self.assertEqual(store.list_invitations(tenant_a), rows_a)
            self.assertEqual(store.list_invitations(tenant_b), rows_b)
            self.assertEqual(auth_path.read_bytes(), bytes_before)

            # Valid own and other-tenant tokens still verify/accept; they are
            # not blocked by failed guesses from another tenant's surface.
            self.assertEqual(
                store.verify_invitation(raw_a)['status'], 'active')
            accepted_a = store.accept_invitation(raw_a)
            self.assertEqual(accepted_a['status'], 'accepted')
            self.assertEqual(accepted_a['tenant_id'], tenant_a)
            self.assertEqual(
                store.verify_invitation(raw_b)['status'], 'active')
            accepted_b = store.accept_invitation(raw_b)
            self.assertEqual(accepted_b['status'], 'accepted')
            self.assertEqual(accepted_b['tenant_id'], tenant_b)
            self.assert_secret_free(
                json.dumps([accepted_a, accepted_b], sort_keys=True),
                raw_a, raw_b)

            # Exact 60s fixed window recovery: an unknown guess is generic 401
            # again (not the permanent rate-limit error).
            clock.value += 60
            with self.assertRaises(InvitationAuthError) as caught:
                store.verify_invitation(UNKNOWN_INVITE)
            self.assertEqual(
                str(caught.exception), 'Invalid or expired invitation')
            self.assert_secret_free(
                str(caught.exception), raw_a, raw_b)


if __name__ == '__main__':
    unittest.main()

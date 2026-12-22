"""A561 focused gate for password-reset and invite failed-attempt throttling.

Synthetic temp private SQLite and injected clocks only. No real accounts,
emails, tokens, customers, secrets, network, provider or LLM calls.

Audit result (read-only first): A556/A477 documented that
``PilotPasswordResetRegistry`` already throttles reset requests per tenant +
normalized account label (3 per 900s, 60s cooldown) but did not throttle
failed token consume/verify attempts; ``PilotInviteRegistry`` issued generic
single-use tokens without a failed-attempt throttle. This lane adds the minimal
fixed 60s/20-failure throttle to those two named auth modules:
``corridor_lifeline/pilot_password_resets.py`` and
``corridor_lifeline/pilot_invites.py``. Existing reset-request throttling is
proven tests-only here; the ``tenant_auth.py`` reset-code existence-oracle gap
and legacy ``pilot_invitations.TenantInvitationStore`` gap documented by A556
remain honest residuals outside the two exact auth modules claimed by this
lane. **NOT YET READY FOR PILOTS** retained.
"""
from contextlib import redirect_stderr
import io
from pathlib import Path
import tempfile
import unittest

from corridor_lifeline import pilot_invites, pilot_password_resets
from corridor_lifeline.mining_server import MiningService

T0 = 1_700_000_000.0
SECRET_MARKER = 'SYNTHETIC-A561-MARKER-7b3e'
UNKNOWN_RESET = 'atpr_' + '0' * 24 + '.' + 'A' * 43
UNKNOWN_INVITE = 'ati_' + '0' * 24 + '.' + 'A' * 43


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


class ResetInviteThrottlingGateTests(unittest.TestCase):
    def assert_secret_free(self, text, *tokens):
        for marker in (SECRET_MARKER, *tokens):
            if marker:
                self.assertNotIn(marker, text)

    def test_password_reset_token_guessing_throttle_generic_isolated_and_recovers(self):
        self.assertEqual(
            pilot_password_resets.FAILED_ATTEMPT_LIMIT, 20)
        self.assertEqual(
            pilot_password_resets.FAILED_ATTEMPT_WINDOW_SECONDS, 60)
        self.assertEqual(
            pilot_password_resets.FAILED_ATTEMPT_RATE_MESSAGE,
            'Too many reset attempts; wait one minute')
        with tempfile.TemporaryDirectory(prefix='a561-reset-') as tmp:
            path = Path(tmp) / 'pilot.sqlite3'
            clock = FakeClock(T0)
            store = pilot_password_resets.PilotPasswordResetRegistry(
                path, now=clock)
            self.addCleanup(store.close)
            alpha = store.request_reset(
                'ten_a561_alpha', account_label='Synthetic Alpha Reset')
            beta = store.request_reset(
                'ten_a561_beta', account_label='Synthetic Beta Reset')
            raw_a = alpha['reset_token']
            raw_b = beta['reset_token']
            rows_before = store.list_resets(
                'ten_a561_alpha', limit=500)
            events_before = store.list_events(
                'ten_a561_alpha', limit=500)
            beta_before = store.list_resets(
                'ten_a561_beta', limit=500)
            bytes_before = path.read_bytes()

            output = io.StringIO()
            with redirect_stderr(output):
                failures = 0
                for attempt in range(20):
                    token = (
                        UNKNOWN_RESET if attempt % 2 == 0
                        else 'malformed-token-' + str(attempt))
                    if attempt % 3 == 0:
                        with self.assertRaises(
                                pilot_password_resets.
                                PasswordResetTokenError) as caught:
                            store.verify_reset(token)
                    else:
                        with self.assertRaises(
                                pilot_password_resets.
                                PasswordResetTokenError) as caught:
                            store.consume_reset(token)
                    self.assertEqual(
                        str(caught.exception),
                        'Invalid or expired reset token')
                    self.assertEqual(caught.exception.status, 401)
                    self.assert_secret_free(
                        str(caught.exception), raw_a, raw_b, token)
                    failures += 1
                self.assertEqual(failures, 20)

                # The 21st unknown/malformed guess is fixed generic 429; no
                # token/label/secret echo and no row/event/file mutation.
                for token in (UNKNOWN_RESET, 'bad-extra-guess', None):
                    with self.assertRaises(
                            pilot_password_resets.
                            PasswordResetRateLimitError) as caught:
                        store.verify_reset(token)
                    self.assertEqual(
                        str(caught.exception),
                        'Too many reset attempts; wait one minute')
                    self.assertEqual(caught.exception.status, 429)
                    self.assertEqual(
                        caught.exception.code,
                        'password_reset_rate_limited')
                    self.assert_secret_free(
                        str(caught.exception), raw_a, raw_b, str(token))
                self.assertEqual(
                    store.list_resets('ten_a561_alpha', limit=500),
                    rows_before)
                self.assertEqual(
                    store.list_events('ten_a561_alpha', limit=500),
                    events_before)
                self.assertEqual(
                    store.list_resets('ten_a561_beta', limit=500),
                    beta_before)
                self.assertEqual(path.read_bytes(), bytes_before)

                # Valid tokens for both tenants remain usable: throttling
                # applies only to failed guesses and does not cross tenants.
                self.assertEqual(
                    store.verify_reset(raw_a)['status'], 'active')
                consumed_a = store.consume_reset(raw_a, actor='synthetic-admin')
                self.assertEqual(consumed_a['status'], 'consumed')
                self.assertEqual(
                    store.verify_reset(raw_b)['status'], 'active')
                self.assertEqual(
                    store.consume_reset(raw_b)['tenant_id'], 'ten_a561_beta')

                # Exact 60s fixed window recovery: old failures age out and
                # the next unknown guess is generic 401 again.
                clock.value += 60
                with self.assertRaises(
                        pilot_password_resets.PasswordResetTokenError) as caught:
                    store.verify_reset(UNKNOWN_RESET)
                self.assertEqual(
                    str(caught.exception),
                    'Invalid or expired reset token')
                self.assert_secret_free(
                    str(caught.exception), raw_a, raw_b)
            self.assertEqual(output.getvalue(), '')

    def test_invite_token_guessing_throttle_generic_isolated_and_recovers(self):
        self.assertEqual(pilot_invites.FAILED_ATTEMPT_LIMIT, 20)
        self.assertEqual(pilot_invites.FAILED_ATTEMPT_WINDOW_SECONDS, 60)
        self.assertEqual(
            pilot_invites.FAILED_ATTEMPT_RATE_MESSAGE,
            'Too many invite attempts; wait one minute')
        self.assertEqual(
            pilot_invites.TenantInviteRateLimitError.status, 429)
        with tempfile.TemporaryDirectory(prefix='a561-invite-') as tmp:
            path = Path(tmp) / 'pilot.sqlite3'
            clock = FakeClock(T0)
            store = pilot_invites.PilotInviteRegistry(path, now=clock)
            self.addCleanup(store.close)
            alpha = store.create_invite('ten_a561_alpha', role='member')
            beta = store.create_invite('ten_a561_beta', role='admin')
            raw_a = alpha['invite_token']
            raw_b = beta['invite_token']
            invites_before = store.list_invites(
                'ten_a561_alpha', limit=500)
            events_before = store.list_events(
                'ten_a561_alpha', limit=500)
            beta_before = store.list_invites(
                'ten_a561_beta', limit=500)
            bytes_before = path.read_bytes()

            output = io.StringIO()
            with redirect_stderr(output):
                for attempt in range(20):
                    token = (
                        UNKNOWN_INVITE if attempt % 2 == 0
                        else 'malformed-invite-' + str(attempt))
                    if attempt % 3 == 0:
                        with self.assertRaises(
                                pilot_invites.TenantInviteTokenError) as caught:
                            store.verify_invite(token)
                    else:
                        with self.assertRaises(
                                pilot_invites.TenantInviteTokenError) as caught:
                            store.accept_invite(token)
                    self.assertEqual(
                        str(caught.exception),
                        'Invalid or expired invite')
                    self.assertEqual(caught.exception.status, 401)
                    self.assert_secret_free(
                        str(caught.exception), raw_a, raw_b, token)
                for token in (UNKNOWN_INVITE, 'bad-extra-invite', None):
                    with self.assertRaises(
                            pilot_invites.TenantInviteRateLimitError) as caught:
                        store.verify_invite(token)
                    self.assertEqual(
                        str(caught.exception),
                        'Too many invite attempts; wait one minute')
                    self.assertEqual(caught.exception.status, 429)
                    self.assertEqual(
                        caught.exception.code, 'tenant_invite_rate_limited')
                    self.assert_secret_free(
                        str(caught.exception), raw_a, raw_b, str(token))
                self.assertEqual(
                    store.list_invites('ten_a561_alpha', limit=500),
                    invites_before)
                self.assertEqual(
                    store.list_events('ten_a561_alpha', limit=500),
                    events_before)
                self.assertEqual(
                    store.list_invites('ten_a561_beta', limit=500),
                    beta_before)
                self.assertEqual(path.read_bytes(), bytes_before)

                # Valid invites are unaffected; both tenants remain isolated.
                self.assertEqual(
                    store.verify_invite(raw_a)['status'], 'active')
                accepted_a = store.accept_invite(
                    raw_a, actor='synthetic-admin')
                self.assertEqual(accepted_a['status'], 'accepted')
                self.assertEqual(
                    store.verify_invite(raw_b)['status'], 'active')
                accepted_b = store.accept_invite(
                    raw_b, actor='synthetic-other-admin')
                self.assertEqual(accepted_b['tenant_id'], 'ten_a561_beta')

                # Exact 60s fixed window recovery.
                clock.value += 60
                with self.assertRaises(
                        pilot_invites.TenantInviteTokenError) as caught:
                    store.verify_invite(UNKNOWN_INVITE)
                self.assertEqual(
                    str(caught.exception),
                    'Invalid or expired invite')
                self.assert_secret_free(
                    str(caught.exception), raw_a, raw_b)
            self.assertEqual(output.getvalue(), '')

    def test_existing_password_reset_request_throttle_is_already_enforced(self):
        with tempfile.TemporaryDirectory(prefix='a561-reset-request-') as tmp:
            path = Path(tmp) / 'pilot.sqlite3'
            clock = FakeClock(T0)
            store = pilot_password_resets.PilotPasswordResetRegistry(
                path, now=clock)
            self.addCleanup(store.close)
            first = store.request_reset(
                'ten_a561_alpha', account_label='Synthetic Rate Label')
            raw_alpha = first['reset_token']
            rows_before = store.list_resets(
                'ten_a561_alpha', limit=500)
            events_before = store.list_events(
                'ten_a561_alpha', limit=500)
            bytes_before = path.read_bytes()
            with self.assertRaises(
                    pilot_password_resets.PasswordResetRateLimitError) as caught:
                store.request_reset(
                    'ten_a561_alpha', account_label='Synthetic Rate Label')
            self.assertEqual(
                str(caught.exception),
                'Too many reset requests; try again later')
            self.assertEqual(caught.exception.status, 429)
            self.assert_secret_free(str(caught.exception), raw_alpha)
            self.assertEqual(
                store.list_resets('ten_a561_alpha', limit=500), rows_before)
            self.assertEqual(
                store.list_events('ten_a561_alpha', limit=500), events_before)
            self.assertEqual(path.read_bytes(), bytes_before)

            # Independent label and tenant buckets remain usable.
            other_label = store.request_reset(
                'ten_a561_alpha', account_label='Synthetic Other Label')
            beta = store.request_reset(
                'ten_a561_beta', account_label='Synthetic Rate Label')
            self.assertEqual(other_label['reset']['tenant_id'], 'ten_a561_alpha')
            self.assertEqual(beta['reset']['tenant_id'], 'ten_a561_beta')
            self.assert_secret_free(
                str(other_label), raw_alpha, beta['reset_token'])
            self.assert_secret_free(
                str(beta), raw_alpha, other_label['reset_token'])

            # Exact 60s cooldown and 3/900s window (injected clock).
            clock.value = T0 + 60
            second = store.request_reset(
                'ten_a561_alpha', account_label='Synthetic Rate Label')
            clock.value = T0 + 120
            third = store.request_reset(
                'ten_a561_alpha', account_label='Synthetic Rate Label')
            self.assertNotEqual(first['reset_token'], second['reset_token'])
            self.assertNotEqual(second['reset_token'], third['reset_token'])
            clock.value = T0 + 180
            with self.assertRaises(
                    pilot_password_resets.PasswordResetRateLimitError) as caught:
                store.request_reset(
                    'ten_a561_alpha', account_label='Synthetic Rate Label')
            self.assertEqual(
                str(caught.exception),
                'Too many reset requests; try again later')
            clock.value = T0 + 901
            recovered = store.request_reset(
                'ten_a561_alpha', account_label='Synthetic Rate Label')
            self.assertEqual(recovered['reset']['status'], 'active')
            self.assertEqual(recovered['reset']['tenant_id'], 'ten_a561_alpha')

    def test_service_wired_reset_consume_returns_generic_429_and_keeps_valid_tokens(self):
        with tempfile.TemporaryDirectory(prefix='a561-service-') as tmp:
            service = MiningService(
                str(Path(tmp) / 'data'), 's' * 32, auth_iterations=1000)
            self.addCleanup(service.close)
            clock = FakeClock(T0)
            service.pilot_password_resets._now = lambda: clock.value
            tenant_a = service.auth.create_tenant('Synthetic A561 Service A')
            tenant_b = service.auth.create_tenant('Synthetic A561 Service B')
            service.auth.create_user(
                tenant_a, 'a561.a@example.invalid',
                'Synthetic-a561-alpha-pass-1', 'admin')
            service.auth.create_user(
                tenant_b, 'a561.b@example.invalid',
                'Synthetic-a561-bravo-pass-2', 'admin')
            _token_a, principal_a = service.auth.authenticate(
                'a561.a@example.invalid', 'Synthetic-a561-alpha-pass-1')
            _token_b, principal_b = service.auth.authenticate(
                'a561.b@example.invalid', 'Synthetic-a561-bravo-pass-2')
            request_a, status_a = service.pilot_request_password_reset(
                principal_a, 'Synthetic Service Reset Label')
            request_b, status_b = service.pilot_request_password_reset(
                principal_b, 'Synthetic Service Reset Label')
            self.assertEqual(status_a, 201)
            self.assertEqual(status_b, 201)
            raw_a = request_a['reset_token']
            raw_b = request_b['reset_token']
            key_a = service._pilot_module_tenant_key(tenant_a)
            rows_before = service.pilot_password_resets.list_resets(
                key_a, limit=500)
            events_before = service.pilot_password_resets.list_events(
                key_a, limit=500)
            for _ in range(20):
                payload, status = service.pilot_consume_password_reset(
                    principal_a, UNKNOWN_RESET)
                self.assertEqual(status, 401)
                self.assertEqual(
                    payload, {'error': 'Invalid or expired reset token'})
                self.assert_secret_free(
                    str(payload), raw_a, raw_b)
            payload, status = service.pilot_consume_password_reset(
                principal_a, UNKNOWN_RESET)
            self.assertEqual(status, 429)
            self.assertEqual(
                payload, {'error': 'Too many reset attempts; wait one minute'})
            self.assert_secret_free(str(payload), raw_a, raw_b)
            self.assertEqual(
                service.pilot_password_resets.list_resets(
                    key_a, limit=500), rows_before)
            self.assertEqual(
                service.pilot_password_resets.list_events(
                    key_a, limit=500), events_before)
            # Valid own-tenant and other-tenant admin tokens still consume.
            consumed_a, status = service.pilot_consume_password_reset(
                principal_a, raw_a)
            self.assertEqual(status, 200, consumed_a)
            self.assertEqual(consumed_a['reset']['status'], 'consumed')
            self.assertEqual(consumed_a['reset']['tenant_id'], tenant_a)
            consumed_b, status = service.pilot_consume_password_reset(
                principal_b, raw_b)
            self.assertEqual(status, 200, consumed_b)
            self.assertEqual(consumed_b['reset']['tenant_id'], tenant_b)
            clock.value += 60
            payload, status = service.pilot_consume_password_reset(
                principal_a, UNKNOWN_RESET)
            self.assertEqual(status, 401)
            self.assertEqual(
                payload, {'error': 'Invalid or expired reset token'})


if __name__ == '__main__':
    unittest.main()

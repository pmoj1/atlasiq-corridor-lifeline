import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from pathlib import Path

from corridor_lifeline.tenant_auth import AuthError, TenantAuthStore


class TenantAuthTests(unittest.TestCase):
    def setUp(self):
        self.clock = [1_000_000.0]
        self.tmp = tempfile.TemporaryDirectory()
        self.store = TenantAuthStore(
            str(Path(self.tmp.name) / "auth.db"), iterations=1000,
            now=lambda: self.clock[0])
        self.tenant_a = self.store.create_tenant("Operator A")
        self.tenant_b = self.store.create_tenant("Operator B")
        self.store.create_user(self.tenant_a, "a@example.com", "correct-horse-12")
        self.store.create_user(self.tenant_b, "b@example.com", "correct-horse-34")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_login_and_session_resolve(self):
        token, principal = self.store.authenticate("A@example.com", "correct-horse-12")
        self.assertEqual(principal["tenant_id"], self.tenant_a)
        self.assertEqual(self.store.resolve_session(token)["email"], "a@example.com")

    def test_wrong_password_and_unknown_email_same_error(self):
        for email, password in [("a@example.com", "wrong-password-1"),
                                ("nobody@example.com", "correct-horse-12")]:
            with self.assertRaises(AuthError) as ctx:
                self.store.authenticate(email, password)
            self.assertEqual(str(ctx.exception), "Invalid email or password")

    def test_tenant_isolation_url_tamper_denied(self):
        _, principal_a = self.store.authenticate("a@example.com", "correct-horse-12")
        self.store.require_tenant(principal_a, self.tenant_a)  # own tenant ok
        with self.assertRaises(AuthError):
            self.store.require_tenant(principal_a, self.tenant_b)

    def test_lockout_after_repeated_failures(self):
        for _ in range(5):
            with self.assertRaises(AuthError):
                self.store.authenticate("a@example.com", "wrong-password-1")
        with self.assertRaises(AuthError) as ctx:
            self.store.authenticate("a@example.com", "correct-horse-12")
        self.assertIn("locked", str(ctx.exception))
        self.clock[0] += 901
        token, _ = self.store.authenticate("a@example.com", "correct-horse-12")
        self.assertTrue(token)

    def test_session_expiry_and_revocation(self):
        token, _ = self.store.authenticate("a@example.com", "correct-horse-12")
        self.store.revoke_session(token)
        with self.assertRaises(AuthError):
            self.store.resolve_session(token)
        token2, _ = self.store.authenticate("a@example.com", "correct-horse-12")
        self.clock[0] += 12 * 3600 + 1
        with self.assertRaises(AuthError):
            self.store.resolve_session(token2)

    def test_weak_password_and_duplicate_email_rejected(self):
        with self.assertRaises(AuthError):
            self.store.create_user(self.tenant_a, "c@example.com", "short")
        with self.assertRaises(AuthError):
            self.store.create_user(self.tenant_b, "a@example.com", "correct-horse-56")

    def test_no_plaintext_secrets_stored(self):
        token, _ = self.store.authenticate("a@example.com", "correct-horse-12")
        raw = Path(self.tmp.name, "auth.db").read_bytes()
        self.assertNotIn(b"correct-horse-12", raw)
        self.assertNotIn(token.encode(), raw)

    def test_malformed_credentials_and_tokens_fail_safely(self):
        for value in (None, {}, [], 42, "x" * 5000, "\ud800"):
            with self.subTest(value_type=type(value).__name__):
                with self.assertRaises(AuthError):
                    self.store.authenticate(value, value)
                with self.assertRaises(AuthError):
                    self.store.resolve_session(value)
                self.store.revoke_session(value)

    def test_dummy_hash_uses_configured_work_factor(self):
        self.assertEqual(int(self.store._dummy_hash.split("$")[1]), 1000)
        with patch("corridor_lifeline.tenant_auth._verify_password", return_value=False) as verify:
            with self.assertRaises(AuthError):
                self.store.authenticate("unknown@example.com", "wrong-password")
            self.assertEqual(verify.call_args.args[1], self.store._dummy_hash)

    def test_parallel_failures_do_not_bypass_lockout(self):
        def fail(_):
            try:
                self.store.authenticate("a@example.com", "wrong-password")
            except AuthError:
                pass
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(fail, range(12)))
        with self.assertRaises(AuthError):
            self.store.authenticate("a@example.com", "correct-horse-12")
        token, _ = self.store.authenticate("b@example.com", "correct-horse-34")
        self.assertTrue(token)

    def test_denial_audit_does_not_disclose_target_tenant(self):
        _, principal = self.store.authenticate("a@example.com", "correct-horse-12")
        with self.assertRaises(AuthError):
            self.store.require_tenant(principal, self.tenant_b)
        audit = self.store.audit_for_tenant(self.tenant_a)
        self.assertNotIn(self.tenant_b, repr(audit))
        self.assertTrue(any(row["event"] == "tenant_access_denied" for row in audit))

    def test_claimed_tenant_must_match_stored_user(self):
        _, principal = self.store.authenticate("a@example.com", "correct-horse-12")
        with self.assertRaises(AuthError):
            self.store.require_tenant({**principal, "tenant_id": self.tenant_b}, self.tenant_b)
        with self.assertRaises(AuthError):
            self.store.require_tenant({}, None)

    def test_session_exact_expiry_and_revocation_audit(self):
        token, _ = self.store.authenticate("a@example.com", "correct-horse-12")
        self.clock[0] += 12 * 3600
        with self.assertRaises(AuthError):
            self.store.resolve_session(token)
        self.store.revoke_session(token)
        self.assertEqual(self.store.audit_for_tenant(self.tenant_a)[0]["event"], "session_revoked")

    def test_failed_auth_audit_rolls_back_session_and_revocation(self):
        token, _ = self.store.authenticate("a@example.com", "correct-horse-12")
        before = self.store._db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        with patch.object(self.store, "_audit", side_effect=RuntimeError("synthetic storage error")):
            with self.assertRaises(RuntimeError):
                self.store.authenticate("a@example.com", "correct-horse-12")
            with self.assertRaises(RuntimeError):
                self.store.revoke_session(token)
        self.assertEqual(self.store._db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], before)
        self.assertEqual(self.store.resolve_session(token)["tenant_id"], self.tenant_a)

    def test_tenant_id_generator_avoids_sensitive_digit_runs_and_integrations(self):
        from corridor_lifeline.pilot_invites import PilotInviteRegistry
        from corridor_lifeline.pilot_password_resets import (
            PilotPasswordResetRegistry,
        )
        import re

        with patch("corridor_lifeline.tenant_auth.secrets.token_hex",
                   side_effect=["1234567890abcdef", "abc123def456abcd"]):
            tenant = self.store.create_tenant("Synthetic Digit Run Tenant")
        self.assertEqual(tenant, "ten_abc123def456abcd")
        self.assertIsNone(re.search(r"\d{9,}", tenant))
        with PilotInviteRegistry(
                ":memory:", now=lambda: 1_000_000.0) as invitations:
            created = invitations.create_invite(tenant, role="member")
            self.assertEqual(created["invite"]["tenant_id"], tenant)
        with PilotPasswordResetRegistry(
                ":memory:", now=lambda: 1_000_000.0) as resets:
            created = resets.request_reset(
                tenant, account_label="Synthetic Route Consume Account")
            self.assertEqual(created["reset"]["tenant_id"], tenant)

    def test_cross_connection_failures_preserve_lockout(self):
        other = TenantAuthStore(str(Path(self.tmp.name) / "auth.db"),
                                iterations=1000, now=lambda: self.clock[0])
        self.addCleanup(other.close)
        def fail(store):
            try:
                store.authenticate("a@example.com", "wrong-password")
            except AuthError:
                pass
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(fail, [self.store, other] * 6))
        with self.assertRaises(AuthError) as ctx:
            other.authenticate("a@example.com", "correct-horse-12")
        self.assertIn("locked", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()

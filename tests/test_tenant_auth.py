import tempfile
import unittest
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


if __name__ == "__main__":
    unittest.main()

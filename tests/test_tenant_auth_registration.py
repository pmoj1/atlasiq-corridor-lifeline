"""Registration, email-confirmation code and password-reset code tests.

Synthetic temp SQLite and a FAKE in-memory MailSender transport only: no
network, no real email provider, no real credentials or customer data.
"""
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline.tenant_auth import (
    AuthError, AuthRateLimitError, MailSender, TenantAuthStore,
    dispatch_auth_route,
)


class FakeMailSender(MailSender):
    def __init__(self):
        self.messages = []

    def send_code(self, *, to_email, code, purpose, expires_at):
        self.messages.append({
            "to_email": to_email, "code": code, "purpose": purpose,
            "expires_at": expires_at,
        })


class FailingMailSender(MailSender):
    def __init__(self):
        self.calls = 0

    def send_code(self, *, to_email, code, purpose, expires_at):
        self.calls += 1
        raise RuntimeError("synthetic transport failure " + str(code))


PASSWORD = "synthetic-correct-horse-12"
NEW_PASSWORD = "synthetic-new-horse-34"
EMAIL_A = "synthetic.register.admin.a@example.invalid"
EMAIL_B = "synthetic.register.admin.b@example.invalid"


class RegistrationAndCodeTests(unittest.TestCase):
    def setUp(self):
        self.clock = [1_000_000.0]
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "auth.sqlite3"
        self.fake = FakeMailSender()
        self.store = TenantAuthStore(
            str(self.db_path), iterations=1000, now=lambda: self.clock[0],
            mail_sender=self.fake)
        self.addCleanup(self.store.close)

    def register(self, name="Synthetic Registered Tenant", email=EMAIL_A,
                 password=PASSWORD):
        before = len(self.fake.messages)
        result = self.store.register_tenant(name, email, password)
        self.assertEqual(len(self.fake.messages), before + 1)
        return result, dict(self.fake.messages[-1])

    def test_register_creates_unverified_admin_and_hashes_code_at_rest(self):
        result, message = self.register()
        self.assertEqual(result["status"], "pending_email_confirmation")
        self.assertEqual(result["tenant_name"], "Synthetic Registered Tenant")
        self.assertEqual(result["email"], EMAIL_A)
        self.assertEqual(result["role"], "admin")
        self.assertFalse(result["email_verified"])
        self.assertTrue(result["verification_required"])
        self.assertEqual(result["code_expires_in_seconds"], 600)
        self.assertTrue(result["tenant_id"].startswith("ten_"))
        self.assertTrue(result["user_id"].startswith("usr_"))
        self.assertNotIn("code", result)
        self.assertEqual(message["to_email"], EMAIL_A)
        self.assertEqual(message["purpose"], "email_confirmation")
        self.assertRegex(message["code"], r"^[0-9]{6}$")
        self.assertEqual(message["expires_at"], self.clock[0] + 600)
        self.assertNotIn(message["code"], repr(result))

        with sqlite3.connect(str(self.db_path)) as db:
            db.row_factory = sqlite3.Row
            user = db.execute(
                "SELECT * FROM users WHERE email=?", (EMAIL_A,)).fetchone()
            self.assertEqual(user["tenant_id"], result["tenant_id"])
            self.assertEqual(user["role"], "admin")
            self.assertEqual(user["email_verified"], 0)
            code_row = db.execute("SELECT * FROM auth_codes").fetchone()
            self.assertEqual(code_row["purpose"], "email_confirmation")
            self.assertEqual(code_row["attempts"], 0)
            self.assertEqual(code_row["max_attempts"], 5)
            self.assertEqual(code_row["created_at"], self.clock[0])
            self.assertEqual(code_row["expires_at"], self.clock[0] + 600)
            self.assertIsNone(code_row["consumed_at"])
            self.assertTrue(code_row["code_hash"].startswith("pbkdf2_sha256$"))
            self.assertNotEqual(code_row["code_hash"], message["code"])

        raw_db = self.db_path.read_bytes()
        self.assertNotIn(message["code"].encode("utf-8"), raw_db)
        self.assertNotIn(PASSWORD.encode("utf-8"), raw_db)
        audit = self.store.audit_for_tenant(result["tenant_id"])
        events = [row["event"] for row in audit]
        self.assertIn("tenant_registered", events)
        self.assertIn("email_confirmation_code_issued", events)
        audit_text = repr(audit)
        self.assertNotIn(message["code"], audit_text)
        self.assertNotIn(PASSWORD, audit_text)
        self.assertTrue(self.store.verify_audit_chain()["ok"])

        # Unverified admin cannot sign in or pass tenant isolation.
        with self.assertRaises(AuthError) as err:
            self.store.authenticate(EMAIL_A, PASSWORD)
        self.assertEqual(str(err.exception), "Invalid email or password")
        forged = {"user_id": result["user_id"],
                  "tenant_id": result["tenant_id"],
                  "email": EMAIL_A, "role": "admin"}
        with self.assertRaises(AuthError):
            self.store.require_tenant(forged, result["tenant_id"])

    def test_duplicate_email_registration_is_atomic(self):
        first, message = self.register()
        with sqlite3.connect(str(self.db_path)) as db:
            counts_before = tuple(db.execute(
                f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("tenants", "users", "auth_codes", "auth_audit"))
        sent_before = len(self.fake.messages)
        with self.assertRaises(AuthError) as err:
            self.store.register_tenant("Another Tenant", EMAIL_A, PASSWORD)
        self.assertEqual(str(err.exception), "That email already has an account")
        with sqlite3.connect(str(self.db_path)) as db:
            counts_after = tuple(db.execute(
                f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("tenants", "users", "auth_codes", "auth_audit"))
        self.assertEqual(counts_before, counts_after)
        self.assertEqual(len(self.fake.messages), sent_before)
        self.assertEqual(first["email"], message["to_email"])

    def test_mail_delivery_failure_rolls_back_registration(self):
        failing = FailingMailSender()
        before = tuple(self.store._db.execute(
            f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("tenants", "users", "auth_codes", "auth_audit"))
        with self.assertRaises(AuthError) as err:
            self.store.register_tenant(
                "Failed Synthetic Tenant", "failed@example.invalid",
                PASSWORD, mail_sender=failing)
        self.assertEqual(str(err.exception), "Email delivery unavailable")
        after = tuple(self.store._db.execute(
            f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("tenants", "users", "auth_codes", "auth_audit"))
        self.assertEqual(before, after)
        self.assertEqual(failing.calls, 1)
        self.assertTrue(self.store.verify_audit_chain()["ok"])
        # A store with no configured sender fails before any write.
        bare = TenantAuthStore(":memory:", iterations=1000,
                               now=lambda: self.clock[0])
        self.addCleanup(bare.close)
        with self.assertRaises(AuthError) as bare_err:
            bare.register_tenant(
                "Bare Tenant", "bare@example.invalid", PASSWORD)
        self.assertEqual(str(bare_err.exception), "Mail sender is not configured")
        self.assertEqual(bare._db.execute("SELECT COUNT(*) FROM users").fetchone()[0], 0)

    def test_verify_code_expiry_attempt_limit_and_replay(self):
        result, message = self.register()
        code = message["code"]
        for attempt in range(1, 5):
            with self.assertRaises(AuthError) as err:
                self.store.verify_email_code(EMAIL_A, "000000" if code != "000000"
                                             else "111111")
            self.assertEqual(str(err.exception),
                             "Invalid or expired verification code")
            row = self.store._db.execute(
                "SELECT attempts, invalidated_at FROM auth_codes").fetchone()
            self.assertEqual(row["attempts"], attempt)
            self.assertIsNone(row["invalidated_at"])
        self.assertEqual(self.store.verify_email_code(EMAIL_A, code)["status"],
                         "email_verified")
        token, principal = self.store.authenticate(EMAIL_A, PASSWORD)
        self.assertEqual(principal, {
            "user_id": result["user_id"], "tenant_id": result["tenant_id"],
            "email": EMAIL_A, "role": "admin"})
        self.assertEqual(self.store.resolve_session(token)["tenant_id"],
                         result["tenant_id"])
        # Replay of a consumed code fails without creating a session.
        with self.assertRaises(AuthError) as replay:
            self.store.verify_email_code(EMAIL_A, code)
        self.assertEqual(str(replay.exception),
                         "Invalid or expired verification code")

        # Expiry at exactly 10 minutes plus five-attempt invalidation.
        self.clock[0] += 10
        result_b, message_b = self.register(email=EMAIL_B)
        self.clock[0] += 600
        with self.assertRaises(AuthError) as expired:
            self.store.verify_email_code(EMAIL_B, message_b["code"])
        self.assertEqual(str(expired.exception),
                         "Invalid or expired verification code")
        with self.assertRaises(AuthError):
            self.store.authenticate(EMAIL_B, PASSWORD)

        self.clock[0] += 1
        result_c, message_c = self.register(email="c@example.invalid")
        for _ in range(5):
            with self.assertRaises(AuthError):
                self.store.verify_email_code("c@example.invalid", "999999"
                                             if message_c["code"] != "999999"
                                             else "888888")
        row = self.store._db.execute(
            "SELECT attempts, invalidated_at FROM auth_codes WHERE user_id=?",
            (result_c["user_id"],)).fetchone()
        self.assertEqual(row["attempts"], 5)
        self.assertEqual(row["invalidated_at"], self.clock[0])
        with self.assertRaises(AuthError):
            self.store.verify_email_code("c@example.invalid", message_c["code"])
        self.assertTrue(self.store.verify_audit_chain()["ok"])
        self.assertTrue(result_b["tenant_id"])

    def test_resend_confirmation_cooldown_and_window_limits(self):
        result, first = self.register()
        # Immediate resend blocked by 60-second cooldown.
        with self.assertRaises(AuthRateLimitError) as err:
            self.store.resend_email_confirmation(EMAIL_A)
        self.assertEqual(str(err.exception),
                         "Too many verification code requests; try again later")
        self.assertEqual(len(self.fake.messages), 1)
        self.clock[0] += 59
        with self.assertRaises(AuthRateLimitError):
            self.store.resend_email_confirmation(EMAIL_A)
        self.clock[0] += 1
        response = self.store.resend_email_confirmation(EMAIL_A)
        self.assertEqual(response, {"status": "code_sent",
                                    "code_expires_in_seconds": 600})
        second = dict(self.fake.messages[-1])
        self.assertEqual(second["purpose"], "email_confirmation")
        self.assertNotEqual(second["code"], first["code"])
        # The old code is no longer active and cannot verify the account.
        self.clock[0] += 60
        self.assertEqual(self.store.resend_email_confirmation(EMAIL_A)["status"],
                         "code_sent")
        third = dict(self.fake.messages[-1])
        self.clock[0] += 60
        with self.assertRaises(AuthRateLimitError):
            self.store.resend_email_confirmation(EMAIL_A)
        self.assertEqual(len(self.fake.messages), 3)
        # After the 15-minute window from the first issue, another code is allowed.
        self.clock[0] = 1_000_000.0 + 901
        self.assertEqual(self.store.resend_email_confirmation(EMAIL_A)["status"],
                         "code_sent")
        fourth = dict(self.fake.messages[-1])
        self.assertNotEqual(fourth["code"], third["code"])
        # Old codes rejected; latest active code verifies.
        for old in (first, second, third):
            if old["code"] != fourth["code"]:
                with self.assertRaises(AuthError):
                    self.store.verify_email_code(EMAIL_A, old["code"])
        # The failed old-code attempts count against the latest active code;
        # resend once more after cooldown and verify the newest code.
        self.clock[0] += 60
        self.assertEqual(self.store.resend_email_confirmation(EMAIL_A)["status"],
                         "code_sent")
        latest = dict(self.fake.messages[-1])
        self.assertEqual(self.store.verify_email_code(EMAIL_A, latest["code"])["status"],
                         "email_verified")
        self.assertTrue(self.store.verify_audit_chain()["ok"])
        self.assertEqual(result["role"], "admin")

    def test_password_reset_code_expiry_attempts_and_session_revocation(self):
        result, confirm_msg = self.register()
        self.store.verify_email_code(EMAIL_A, confirm_msg["code"])
        token, _ = self.store.authenticate(EMAIL_A, PASSWORD)
        # Lock the account with five failed logins; code reset must unlock it.
        for _ in range(5):
            with self.assertRaises(AuthError):
                self.store.authenticate(EMAIL_A, "wrong-synthetic-password")
        with self.assertRaises(AuthError) as locked:
            self.store.authenticate(EMAIL_A, PASSWORD)
        self.assertIn("locked", str(locked.exception))

        unknown = self.store.request_password_reset_code("unknown@example.invalid")
        self.assertEqual(unknown, {"status": "code_sent",
                                   "code_expires_in_seconds": 600})
        self.assertEqual(len(self.fake.messages), 1)  # no mail for unknown
        self.assertEqual(self.store.request_password_reset_code(EMAIL_A),
                         {"status": "code_sent",
                          "code_expires_in_seconds": 600})
        reset_msg = dict(self.fake.messages[-1])
        self.assertEqual(reset_msg["purpose"], "password_reset")
        self.assertEqual(reset_msg["expires_at"], self.clock[0] + 600)
        raw_db = self.db_path.read_bytes()
        self.assertNotIn(reset_msg["code"].encode("utf-8"), raw_db)
        # Three wrong attempts then success still works under 5-attempt cap.
        for _ in range(3):
            with self.assertRaises(AuthError) as wrong:
                self.store.confirm_password_reset_code(
                    EMAIL_A, "123456" if reset_msg["code"] != "123456" else "654321",
                    NEW_PASSWORD)
            self.assertEqual(str(wrong.exception),
                             "Invalid or expired password reset code")
        done = self.store.confirm_password_reset_code(
            EMAIL_A, reset_msg["code"], NEW_PASSWORD)
        self.assertEqual(done["status"], "password_reset")
        self.assertEqual(done["sessions_revoked"], 1)
        self.assertTrue(done["email_verified"])
        with self.assertRaises(AuthError):
            self.store.resolve_session(token)
        with self.assertRaises(AuthError):
            self.store.authenticate(EMAIL_A, PASSWORD)
        new_token, principal = self.store.authenticate(EMAIL_A, NEW_PASSWORD)
        self.assertEqual(principal["tenant_id"], result["tenant_id"])
        self.assertTrue(new_token)

        # Expired reset code at exactly 600 seconds fails and changes nothing.
        self.clock[0] += 60
        self.store.request_password_reset_code(EMAIL_A)
        expired_msg = dict(self.fake.messages[-1])
        self.clock[0] += 600
        with self.assertRaises(AuthError) as expired:
            self.store.confirm_password_reset_code(
                EMAIL_A, expired_msg["code"], "synthetic-another-horse-56")
        self.assertEqual(str(expired.exception),
                         "Invalid or expired password reset code")
        self.assertTrue(self.store.authenticate(EMAIL_A, NEW_PASSWORD)[0])

        # Five wrong attempts invalidates the active reset code.
        self.clock[0] += 61
        self.store.request_password_reset_code(EMAIL_A)
        reset_msg2 = dict(self.fake.messages[-1])
        bad = "000000" if reset_msg2["code"] != "000000" else "111111"
        for _ in range(5):
            with self.assertRaises(AuthError):
                self.store.confirm_password_reset_code(EMAIL_A, bad, NEW_PASSWORD)
        with self.assertRaises(AuthError):
            self.store.confirm_password_reset_code(
                EMAIL_A, reset_msg2["code"], NEW_PASSWORD)
        self.assertTrue(self.store.verify_audit_chain()["ok"])
        events = [row["event"] for row in
                  self.store.audit_for_tenant(result["tenant_id"])]
        self.assertIn("password_reset_completed", events)
        self.assertIn("code_verification_failed", events)

    def test_password_reset_cross_tenant_isolation(self):
        result_a, msg_a = self.register(
            name="Synthetic Tenant A", email=EMAIL_A, password=PASSWORD)
        result_b, msg_b = self.register(
            name="Synthetic Tenant B", email=EMAIL_B, password=PASSWORD)
        # A's code cannot verify B, even with either tenant id.
        for tenant in (result_a["tenant_id"], result_b["tenant_id"], None):
            with self.assertRaises(AuthError) as cross:
                self.store.verify_email_code(
                    EMAIL_B, msg_a["code"], tenant_id=tenant)
            self.assertEqual(str(cross.exception),
                             "Invalid or expired verification code")
        self.assertEqual(self.store._db.execute(
            "SELECT email_verified FROM users WHERE email=?", (EMAIL_B,)).fetchone()[0], 0)
        # B verifies with B tenant; A-like tenant id is denied.
        with self.assertRaises(AuthError):
            self.store.verify_email_code(
                EMAIL_B, msg_b["code"], tenant_id=result_a["tenant_id"])
        self.assertEqual(self.store.verify_email_code(
            EMAIL_B, msg_b["code"], tenant_id=result_b["tenant_id"])["status"],
            "email_verified")
        self.store.verify_email_code(EMAIL_A, msg_a["code"])
        self.store.authenticate(EMAIL_A, PASSWORD)
        self.store.authenticate(EMAIL_B, PASSWORD)

        # Cross-tenant reset requests send no mail and do not create codes.
        mails_before = len(self.fake.messages)
        for email, tenant in ((EMAIL_B, result_a["tenant_id"]),
                              (EMAIL_A, result_b["tenant_id"]),
                              (EMAIL_B, "ten_missing")):
            self.assertEqual(self.store.request_password_reset_code(
                email, tenant_id=tenant),
                {"status": "code_sent", "code_expires_in_seconds": 600})
        self.assertEqual(len(self.fake.messages), mails_before)

        self.store.request_password_reset_code(
            EMAIL_B, tenant_id=result_b["tenant_id"])
        reset_b = dict(self.fake.messages[-1])
        # A's tenant id cannot consume B's reset code or change B's password.
        with self.assertRaises(AuthError) as cross_reset:
            self.store.confirm_password_reset_code(
                EMAIL_B, reset_b["code"], NEW_PASSWORD,
                tenant_id=result_a["tenant_id"])
        self.assertEqual(str(cross_reset.exception),
                         "Invalid or expired password reset code")
        with self.assertRaises(AuthError):
            self.store.authenticate(EMAIL_B, NEW_PASSWORD)
        self.assertTrue(self.store.authenticate(EMAIL_B, PASSWORD)[0])
        # Cross-tenant resend-style request and target failure do not mutate B.
        # Confirm B with own tenant works; A password unchanged.
        confirmed = self.store.confirm_password_reset_code(
            EMAIL_B, reset_b["code"], NEW_PASSWORD,
            tenant_id=result_b["tenant_id"])
        self.assertEqual(confirmed["status"], "password_reset")
        self.assertTrue(self.store.authenticate(EMAIL_B, NEW_PASSWORD)[0])
        self.assertTrue(self.store.authenticate(EMAIL_A, PASSWORD)[0])
        audit_a = repr(self.store.audit_for_tenant(result_a["tenant_id"]))
        self.assertNotIn(EMAIL_B, audit_a)
        self.assertTrue(self.store.verify_audit_chain()["ok"])

    def test_reset_request_cooldown_and_window_limits(self):
        self.store.create_tenant("Synthetic Reset Limit Tenant")
        tenant = self.store._db.execute(
            "SELECT id FROM tenants ORDER BY rowid DESC LIMIT 1").fetchone()["id"]
        self.store.create_user(tenant, "limit@example.invalid", PASSWORD, "admin")
        self.assertEqual(self.store.request_password_reset_code(
            "limit@example.invalid")["status"], "code_sent")
        self.assertEqual(len(self.fake.messages), 1)
        with self.assertRaises(AuthRateLimitError):
            self.store.request_password_reset_code("limit@example.invalid")
        self.clock[0] += 60
        self.assertEqual(self.store.request_password_reset_code(
            "limit@example.invalid")["status"], "code_sent")
        self.clock[0] += 60
        self.assertEqual(self.store.request_password_reset_code(
            "limit@example.invalid")["status"], "code_sent")
        self.clock[0] += 60
        with self.assertRaises(AuthRateLimitError):
            self.store.request_password_reset_code("limit@example.invalid")
        self.assertEqual(len(self.fake.messages), 3)
        self.clock[0] = 1_000_000.0 + 901
        self.assertEqual(self.store.request_password_reset_code(
            "limit@example.invalid")["status"], "code_sent")

    def test_route_dispatch_statuses_and_no_secret_leak(self):
        sender = FakeMailSender()
        status, body = dispatch_auth_route(
            self.store, "GET", "/api/auth/register", {}, mail_sender=sender)
        self.assertEqual(status, 404)
        self.assertEqual(body, {"error": "Not found"})
        status, body = dispatch_auth_route(
            self.store, "POST", "/api/auth/register", None, mail_sender=sender)
        self.assertEqual(status, 400)
        status, body = dispatch_auth_route(
            self.store, "POST", "/api/auth/register",
            {"name": "Synthetic Route Tenant", "email": EMAIL_A,
             "password": PASSWORD}, mail_sender=sender)
        self.assertEqual(status, 201)
        self.assertEqual(body["status"], "pending_email_confirmation")
        self.assertNotIn("code", body)
        self.assertNotIn(PASSWORD, repr(body))
        message = sender.messages[-1]
        status, wrong = dispatch_auth_route(
            self.store, "POST", "/api/auth/verify-email",
            {"email": EMAIL_A,
             "code": "000000" if message["code"] != "000000" else "111111"},
            mail_sender=sender)
        self.assertEqual(status, 400)
        self.assertEqual(wrong["error"], "Invalid or expired verification code")
        self.assertNotIn(message["code"], repr(wrong))
        status, verified = dispatch_auth_route(
            self.store, "POST", "/api/auth/verify-email",
            {"email": EMAIL_A, "code": message["code"]}, mail_sender=sender)
        self.assertEqual(status, 200)
        self.assertEqual(verified["status"], "email_verified")
        status, limited = dispatch_auth_route(
            self.store, "POST", "/api/auth/password-reset/request",
            {"email": EMAIL_A}, mail_sender=sender)
        self.assertEqual(status, 200)
        self.assertEqual(limited, {"status": "code_sent",
                                   "code_expires_in_seconds": 600})
        status, limited = dispatch_auth_route(
            self.store, "POST", "/api/auth/password-reset/request",
            {"email": EMAIL_A}, mail_sender=sender)
        self.assertEqual(status, 429)
        self.assertEqual(limited["error"],
                         "Too many verification code requests; try again later")
        reset_code = sender.messages[-1]["code"]
        status, reset = dispatch_auth_route(
            self.store, "POST", "/api/auth/password-reset/confirm",
            {"email": EMAIL_A, "code": reset_code,
             "new_password": NEW_PASSWORD}, mail_sender=sender)
        self.assertEqual(status, 200)
        self.assertEqual(reset["status"], "password_reset")
        self.assertNotIn(reset_code, repr(reset))
        self.assertNotIn(NEW_PASSWORD, repr(reset))
        status, missing = dispatch_auth_route(
            self.store, "POST", "/api/auth/register",
            {"name": "No Sender", "email": "nosender2@example.invalid",
             "password": PASSWORD}, mail_sender=None)
        # self.store has a configured fake sender on __init__, so it succeeds.
        self.assertEqual(status, 201)
        status, invalid = dispatch_auth_route(
            self.store, "POST", "/api/auth/register",
            {"name": "Bad Email", "email": "not-an-email", "password": PASSWORD},
            mail_sender=sender)
        self.assertEqual(status, 400)
        self.assertNotIn("not-an-email", repr(invalid))
        self.assertTrue(self.store.verify_audit_chain()["ok"])


if __name__ == "__main__":
    unittest.main()

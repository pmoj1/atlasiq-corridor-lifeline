"""A64: pilot credential storage + password policy proof.

Synthetic temp SQLite + loopback HTTP only, synthetic passwords only. Proves:
(a) stored password material is a salted PBKDF2 hash and no plaintext appears
    in DB rows/bytes, audit entries, or error responses;
(b) two users with the same password get distinct per-user salts/digests;
(c) below-minimum passwords are rejected with the policy error and no user
    or audit event is created;
(d) operator password reset invalidates the old password and all existing
    target sessions while another user's session survives.
"""
import io
import json
import re
import tempfile
import threading
import unittest
from contextlib import redirect_stderr
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.tenant_auth import AuthError

TOKEN = 'x' * 32
PASSWORD_A = 'synthetic-correct-horse-A1'
PASSWORD_B = 'synthetic-correct-horse-B1'
NEW_PASSWORD = 'synthetic-new-horse-C1'
WRONG_PASSWORD = 'synthetic-wrong-password-9'
POLICY_ERROR = 'Password must be 12 characters or more and at most 4096 bytes'
HEX32 = re.compile(r'^[0-9a-f]{32}$')
HEX64 = re.compile(r'^[0-9a-f]{64}$')


class PilotCredentialStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.store = self.service.auth
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant_a = self.store.create_tenant('Operator A')
        self.tenant_b = self.store.create_tenant('Operator B')
        self.user_a = self.store.create_user(
            self.tenant_a, 'a@example.com', PASSWORD_A, 'admin')
        self.user_b = self.store.create_user(
            self.tenant_b, 'b@example.com', PASSWORD_A, 'member')

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def post_json(self, path, body, cookie=''):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf,
                   'Content-Type': 'application/json'}
        if cookie:
            headers['Cookie'] = cookie
        req = Request(self.base + path, data=json.dumps(body).encode(),
                      headers=headers, method='POST')
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw = resp.read()
        return resp.status, json.loads(raw), resp.headers

    def raw_db_text(self):
        path = Path(self.tmp.name, 'auth.sqlite3')
        blob = path.read_bytes()
        rows = []
        for table in ('tenants', 'users', 'sessions', 'auth_audit'):
            for row in self.store._db.execute(f'SELECT * FROM {table}'):
                rows.append(repr(tuple(row)))
        return blob, '\n'.join(rows)

    def test_a_salted_hashes_and_no_plaintext_in_db_audit_or_error_responses(self):
        blob, rows = self.raw_db_text()
        hashes = {}
        for email in ('a@example.com', 'b@example.com'):
            row = self.store._db.execute(
                'SELECT password_hash FROM users WHERE email=?', (email,)).fetchone()
            stored = row['password_hash']
            self.assertNotIn(PASSWORD_A, stored)
            self.assertNotIn(PASSWORD_A.encode(), blob)
            self.assertNotIn(PASSWORD_A, rows)
            parts = stored.split('$')
            self.assertEqual(len(parts), 4)
            scheme, iterations, salt, digest = parts
            self.assertEqual(scheme, 'pbkdf2_sha256')
            self.assertEqual(iterations, '1000')
            self.assertRegex(salt, HEX32)
            self.assertRegex(digest, HEX64)
            hashes[email] = (salt, digest)
        # (b) Same password, two users -> distinct per-user salt and digest.
        self.assertNotEqual(hashes['a@example.com'][0], hashes['b@example.com'][0])
        self.assertNotEqual(hashes['a@example.com'][1], hashes['b@example.com'][1])

        # Audit entries never contain plaintext or hash material.
        audit_blob = json.dumps(self.store.audit_for_tenant(self.tenant_a))
        for secret in (PASSWORD_A, PASSWORD_B, NEW_PASSWORD, 'pbkdf2', 'sha256'):
            self.assertNotIn(secret, audit_blob)
        self.assertTrue(self.store.verify_audit_chain()['ok'])

        # Error responses never echo plaintext, attempted passwords or hashes.
        with redirect_stderr(io.StringIO()):
            status, payload, _ = self.post_json(
                '/api/pilot/login', {'email': 'a@example.com', 'password': WRONG_PASSWORD})
        self.assertEqual(status, 401)
        self.assertEqual({k: v for k, v in payload.items() if k != 'request_id'},
                         {'error': 'Invalid email or password'})
        body_text = json.dumps(payload)
        for secret in (PASSWORD_A, PASSWORD_B, WRONG_PASSWORD, 'pbkdf2', 'sha256'):
            self.assertNotIn(secret, body_text)

        # Store-level AuthError messages likewise never echo the submitted value.
        with self.assertRaises(AuthError) as exc:
            self.store.authenticate('a@example.com', WRONG_PASSWORD)
        self.assertEqual(str(exc.exception), 'Invalid email or password')
        self.assertNotIn(WRONG_PASSWORD, str(exc.exception))
        self.assertNotIn(PASSWORD_A, str(exc.exception))

    def test_c_below_minimum_passwords_rejected_generically_without_creating_user(self):
        before_users = self.store._db.execute(
            'SELECT COUNT(*) FROM users').fetchone()[0]
        before_audit = self.store._db.execute(
            'SELECT COUNT(*) FROM auth_audit').fetchone()[0]
        for index, weak in enumerate(('short', 'short123456', 'x' * 11, '', None, 12345678901)):
            email = f'weak{index}@example.com'
            with self.subTest(weak=weak):
                with self.assertRaises(AuthError) as exc:
                    self.store.create_user(self.tenant_a, email, weak)
                self.assertEqual(str(exc.exception), POLICY_ERROR)
                if isinstance(weak, str) and weak:
                    self.assertNotIn(weak, str(exc.exception))
                self.assertEqual(self.store._db.execute(
                    'SELECT COUNT(*) FROM users WHERE email=?', (email,)).fetchone()[0], 0)
        self.assertEqual(self.store._db.execute(
            'SELECT COUNT(*) FROM users').fetchone()[0], before_users)
        self.assertEqual(self.store._db.execute(
            'SELECT COUNT(*) FROM auth_audit').fetchone()[0], before_audit)
        self.assertEqual(self.store._db.execute(
            "SELECT COUNT(*) FROM auth_audit WHERE event='user_created'").fetchone()[0], 2)
        self.assertTrue(self.store.verify_audit_chain()['ok'])

    def test_d_password_reset_invalidates_old_password_and_existing_sessions(self):
        old_token_1, _ = self.store.authenticate('a@example.com', PASSWORD_A)
        old_token_2, _ = self.store.authenticate('A@EXAMPLE.COM', PASSWORD_A)
        other_token, _ = self.store.authenticate('b@example.com', PASSWORD_A)
        old_hash = self.store._db.execute(
            'SELECT password_hash FROM users WHERE email=?', ('a@example.com',)).fetchone()[0]

        result = self.store.reset_password(self.tenant_a, 'A@Example.com', NEW_PASSWORD)
        self.assertEqual(result['status'], 'password_reset')
        self.assertEqual(result['user_id'], self.user_a)
        self.assertEqual(result['tenant_id'], self.tenant_a)
        self.assertEqual(result['email'], 'a@example.com')
        self.assertEqual(result['sessions_revoked'], 2)
        new_hash = self.store._db.execute(
            'SELECT password_hash FROM users WHERE email=?', ('a@example.com',)).fetchone()[0]
        self.assertNotEqual(new_hash, old_hash)
        self.assertNotIn(NEW_PASSWORD, new_hash)

        # Old password and all pre-reset target sessions are invalid.
        with self.assertRaises(AuthError) as old_exc:
            self.store.authenticate('a@example.com', PASSWORD_A)
        self.assertEqual(str(old_exc.exception), 'Invalid email or password')
        for old_token in (old_token_1, old_token_2):
            with self.assertRaises(AuthError):
                self.store.resolve_session(old_token)
        # Another account's session survives.
        self.assertEqual(self.store.resolve_session(other_token)['user_id'], self.user_b)
        # New password works immediately and starts a fresh session.
        new_token, principal = self.store.authenticate('a@example.com', NEW_PASSWORD)
        self.assertEqual(principal['user_id'], self.user_a)
        self.assertEqual(self.store.resolve_session(new_token)['user_id'], self.user_a)
        rows = self.store._db.execute(
            'SELECT token_hash, revoked FROM sessions WHERE user_id=?',
            (self.user_a,)).fetchall()
        self.assertEqual(len(rows), 3)
        self.assertEqual(sum(1 for row in rows if row['revoked'] == 0), 1)

        # Plaintext old/new passwords stay out of DB, audit and HTTP error body.
        blob, raw_rows = self.raw_db_text()
        for secret in (PASSWORD_A, NEW_PASSWORD):
            self.assertNotIn(secret.encode(), blob)
            self.assertNotIn(secret, raw_rows)
        audit_blob = json.dumps(self.store.audit_for_tenant(self.tenant_a))
        for secret in (PASSWORD_A, NEW_PASSWORD, 'pbkdf2', 'sha256'):
            self.assertNotIn(secret, audit_blob)
        self.assertIn('password_reset', [row['event'] for row in
                                         self.store.audit_for_tenant(self.tenant_a)])
        with redirect_stderr(io.StringIO()):
            status, payload, _ = self.post_json(
                '/api/pilot/login', {'email': 'a@example.com', 'password': PASSWORD_A})
        self.assertEqual(status, 401)
        self.assertEqual({k: v for k, v in payload.items() if k != 'request_id'},
                         {'error': 'Invalid email or password'})
        body_text = json.dumps(payload)
        for secret in (PASSWORD_A, NEW_PASSWORD, 'pbkdf2', 'sha256'):
            self.assertNotIn(secret, body_text)
        self.assertTrue(self.store.verify_audit_chain()['ok'])


if __name__ == '__main__':
    unittest.main()

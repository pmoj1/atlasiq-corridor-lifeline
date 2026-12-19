"""A43 pilot account lifecycle operator operations tests (backend/CLI only).

Synthetic/local temporary databases only. Covers operator password reset/
change (hidden prompt, unlocks account, revokes all target sessions), disable
user (generic login rejection, revokes sessions, stale session/principal cannot
resurrect), re-enable user, idempotence, cross-tenant isolation, audit events
and existing login/session/HTTP behavior.
"""
from contextlib import redirect_stderr, redirect_stdout
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from corridor_lifeline import pilot_admin, tenant_auth
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.tenant_auth import AuthError, TenantAuthStore

PASSWORD_A = 'correct-horse-A43-a'
PASSWORD_A2 = 'correct-horse-A43-a2'
PASSWORD_B = 'correct-horse-A43-b'
NEW_PASSWORD = 'new-horse-A43-pass'
NEW_PASSWORD_2 = 'new-horse-A43-pass-2'


class LifecycleStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / 'auth.sqlite3')
        self.store = TenantAuthStore(self.path, iterations=1000)
        self.addCleanup(self.store.close)
        self.tenant_a = self.store.create_tenant('Operator A')
        self.tenant_b = self.store.create_tenant('Operator B')
        self.user_a = self.store.create_user(self.tenant_a, 'a@example.com', PASSWORD_A, 'admin')
        self.user_a2 = self.store.create_user(self.tenant_a, 'a2@example.com', PASSWORD_A, 'member')
        self.user_b = self.store.create_user(self.tenant_b, 'b@example.com', PASSWORD_B, 'member')

    def events(self, tenant_id):
        return [row['event'] for row in self.store.audit_for_tenant(tenant_id)]

    def test_reset_password_revokes_all_target_sessions_unlocks_and_audits(self):
        token_a1, _ = self.store.authenticate('a@example.com', PASSWORD_A)
        token_a2, _ = self.store.authenticate('a@example.com', PASSWORD_A)
        token_other, _ = self.store.authenticate('a2@example.com', PASSWORD_A)
        # Lock target with 5 wrong attempts before operator reset.
        for _ in range(5):
            with self.assertRaises(AuthError):
                self.store.authenticate('a@example.com', 'wrong-password-1')
        with self.assertRaises(AuthError) as locked:
            self.store.authenticate('a@example.com', PASSWORD_A)
        self.assertIn('locked', str(locked.exception).lower())
        result = self.store.reset_password(self.tenant_a, 'A@Example.com', NEW_PASSWORD)
        self.assertEqual(result['status'], 'password_reset')
        self.assertEqual(result['user_id'], self.user_a)
        self.assertEqual(result['tenant_id'], self.tenant_a)
        self.assertEqual(result['email'], 'a@example.com')
        self.assertEqual(result['sessions_revoked'], 2)
        # Old password fails; new password works immediately (lockout cleared).
        with self.assertRaises(AuthError) as old:
            self.store.authenticate('a@example.com', PASSWORD_A)
        self.assertEqual(str(old.exception), 'Invalid email or password')
        new_token, principal = self.store.authenticate('a@example.com', NEW_PASSWORD)
        self.assertEqual(principal['user_id'], self.user_a)
        self.assertTrue(new_token)
        # All pre-reset tokens for the target fail; other account's token survives.
        for old_token in (token_a1, token_a2):
            with self.assertRaises(AuthError):
                self.store.resolve_session(old_token)
        self.assertEqual(self.store.resolve_session(token_other)['user_id'], self.user_a2)
        rows = self.store._db.execute(
            "SELECT token_hash, revoked FROM sessions WHERE user_id=?", (self.user_a,)).fetchall()
        self.assertEqual(len(rows), 3)
        self.assertEqual(sum(1 for row in rows if row['revoked'] == 0), 1)
        # Password hashes never appear in audit/result; lifecycle event recorded.
        audit_blob = json.dumps(self.store.audit_for_tenant(self.tenant_a))
        for secret in (NEW_PASSWORD, PASSWORD_A, 'pbkdf2', 'sha256'):
            self.assertNotIn(secret, audit_blob)
        self.assertIn('password_reset', self.events(self.tenant_a))
        event = next(row for row in self.store.audit_for_tenant(self.tenant_a)
                     if row['event'] == 'password_reset')
        self.assertEqual(event['user_id'], self.user_a)
        self.assertEqual(event['tenant_id'], self.tenant_a)
        self.assertEqual(json.loads(event['detail']), {'sessions_revoked': 2})
        self.assertTrue(self.store.verify_audit_chain()['ok'])

    def test_disable_blocks_login_generically_revokes_sessions_and_enable_restores(self):
        token_a1, _ = self.store.authenticate('a@example.com', PASSWORD_A)
        token_a2, _ = self.store.authenticate('a@example.com', PASSWORD_A)
        token_other, _ = self.store.authenticate('a2@example.com', PASSWORD_A)
        token_b, _ = self.store.authenticate('b@example.com', PASSWORD_B)
        unknown_error = None
        try:
            self.store.authenticate('nobody@example.com', 'wrong-password-1')
        except AuthError as exc:
            unknown_error = str(exc)
        result = self.store.disable_user(self.tenant_a, 'a@example.com')
        self.assertEqual(result['status'], 'disabled')
        self.assertFalse(result['already_disabled'])
        self.assertEqual(result['sessions_revoked'], 2)
        # Old sessions cannot resolve.
        for old_token in (token_a1, token_a2):
            with self.assertRaises(AuthError):
                self.store.resolve_session(old_token)
        self.assertEqual(self.store.resolve_session(token_other)['user_id'], self.user_a2)
        self.assertEqual(self.store.resolve_session(token_b)['user_id'], self.user_b)
        # Correct and wrong passwords both get the exact generic error, no sessions.
        for password in (PASSWORD_A, 'wrong-password-1'):
            with self.assertRaises(AuthError) as exc:
                self.store.authenticate('a@example.com', password)
            self.assertEqual(str(exc.exception), 'Invalid email or password')
            self.assertEqual(str(exc.exception), unknown_error)
            self.assertNotIn('disabled', str(exc.exception).lower())
            self.assertNotIn('locked', str(exc.exception).lower())
        # Disabled login attempts do not increment failures (still zero).
        state = self.store._db.execute(
            "SELECT failed_attempts, locked_until, disabled FROM users WHERE id=?",
            (self.user_a,)).fetchone()
        self.assertEqual((state['failed_attempts'], state['locked_until'], state['disabled']),
                         (0, 0, 1))
        # Re-enable restores login with the existing password and records audit.
        result = self.store.enable_user(self.tenant_a, 'a@example.com')
        self.assertEqual(result['status'], 'enabled')
        self.assertFalse(result['already_enabled'])
        self.assertEqual(result['sessions_revoked'], 0)
        revived, principal = self.store.authenticate('a@example.com', PASSWORD_A)
        self.assertEqual(principal['user_id'], self.user_a)
        self.assertTrue(revived)
        for old_token in (token_a1, token_a2):
            with self.assertRaises(AuthError):
                self.store.resolve_session(old_token)
        self.assertIn('user_disabled', self.events(self.tenant_a))
        self.assertIn('user_enabled', self.events(self.tenant_a))
        disabled_event = next(row for row in self.store.audit_for_tenant(self.tenant_a)
                              if row['event'] == 'user_disabled')
        self.assertEqual(disabled_event['user_id'], self.user_a)
        self.assertEqual(json.loads(disabled_event['detail']),
                         {'already_disabled': False, 'sessions_revoked': 2})
        enabled_event = next(row for row in self.store.audit_for_tenant(self.tenant_a)
                             if row['event'] == 'user_enabled')
        self.assertEqual(json.loads(enabled_event['detail']),
                         {'already_enabled': False, 'sessions_revoked': 0})
        audit_blob = json.dumps(self.store.audit_for_tenant(self.tenant_a))
        self.assertNotIn(PASSWORD_A, audit_blob)
        self.assertNotIn('pbkdf2', audit_blob)
        self.assertTrue(self.store.verify_audit_chain()['ok'])

    def test_disabled_user_cannot_resolve_unrevoked_stale_session_or_require_tenant(self):
        token, principal = self.store.authenticate('a@example.com', PASSWORD_A)
        self.store.disable_user(self.tenant_a, 'a@example.com')
        token_hash = __import__('hashlib').sha256(token.encode()).hexdigest()
        # Simulate a residual/unrevoked row; disabled flag alone must deny auth.
        with self.store._lock:
            self.store._db.execute('UPDATE sessions SET revoked=0 WHERE token_hash=?', (token_hash,))
            self.store._db.commit()
        with self.assertRaises(AuthError):
            self.store.resolve_session(token)
        with self.assertRaises(AuthError):
            self.store.require_tenant(principal, self.tenant_a)
        # Enable also revokes any residual row so the old token can never revive.
        self.store.enable_user(self.tenant_a, 'a@example.com')
        row = self.store._db.execute(
            'SELECT revoked FROM sessions WHERE token_hash=?', (token_hash,)).fetchone()
        self.assertEqual(row['revoked'], 1)
        with self.assertRaises(AuthError):
            self.store.resolve_session(token)

    def test_disable_and_enable_are_idempotent_and_flag_already_state(self):
        self.store.disable_user(self.tenant_a, 'a@example.com')
        second = self.store.disable_user(self.tenant_a, 'a@example.com')
        self.assertTrue(second['already_disabled'])
        self.assertEqual(second['sessions_revoked'], 0)
        self.store.enable_user(self.tenant_a, 'a@example.com')
        again = self.store.enable_user(self.tenant_a, 'a@example.com')
        self.assertTrue(again['already_enabled'])
        self.assertEqual(again['sessions_revoked'], 0)
        self.assertTrue(self.store.verify_audit_chain()['ok'])

    def test_cross_tenant_operator_ops_are_generic_and_do_not_touch_other_tenant(self):
        token_b, principal_b = self.store.authenticate('b@example.com', PASSWORD_B)
        before_users = self.store._db.execute(
            "SELECT id, tenant_id, email, password_hash, disabled, failed_attempts, locked_until"
            " FROM users ORDER BY id").fetchall()
        before_users = [dict(row) for row in before_users]
        before_sessions = [dict(row) for row in self.store._db.execute(
            'SELECT token_hash, user_id, expires_at, revoked FROM sessions ORDER BY token_hash')]
        # Using tenant A's id with tenant B's email is identical to a missing email:
        # generic AuthError and zero modifications to B or any other row.
        with self.assertRaises(AuthError) as wrong_tenant_reset:
            self.store.reset_password(self.tenant_a, 'b@example.com', NEW_PASSWORD)
        with self.assertRaises(AuthError) as missing_reset:
            self.store.reset_password(self.tenant_a, 'missing@example.com', NEW_PASSWORD)
        self.assertEqual(str(wrong_tenant_reset.exception), 'User not found')
        self.assertEqual(str(wrong_tenant_reset.exception), str(missing_reset.exception))
        for call in (
            lambda: self.store.disable_user(self.tenant_a, 'b@example.com'),
            lambda: self.store.enable_user(self.tenant_a, 'b@example.com'),
            lambda: self.store.disable_user(self.tenant_b, 'a@example.com'),
            lambda: self.store.enable_user(self.tenant_b, 'a@example.com'),
        ):
            with self.assertRaises(AuthError) as exc:
                call()
            self.assertEqual(str(exc.exception), 'User not found')
        for bad_tenant, bad_email in ((None, 'b@example.com'), ('', 'b@example.com'),
                                      (self.tenant_a, None), (self.tenant_a, 'not-an-email'),
                                      ('ten_wrong', 'b@example.com')):
            with self.assertRaises(AuthError) as exc:
                self.store.disable_user(bad_tenant, bad_email)
            self.assertEqual(str(exc.exception), 'User not found')
        after_users = [dict(row) for row in self.store._db.execute(
            "SELECT id, tenant_id, email, password_hash, disabled, failed_attempts, locked_until"
            " FROM users ORDER BY id")]
        self.assertEqual(after_users, before_users)
        after_sessions = [dict(row) for row in self.store._db.execute(
            'SELECT token_hash, user_id, expires_at, revoked FROM sessions ORDER BY token_hash')]
        self.assertEqual(after_sessions, before_sessions)
        # Tenant B's session and password remain valid; no lifecycle audit leaks to A.
        self.assertEqual(self.store.resolve_session(token_b)['user_id'], self.user_b)
        self.assertEqual(self.store.authenticate('b@example.com', PASSWORD_B)[1]['tenant_id'],
                         self.tenant_b)
        self.assertNotIn('password_reset', self.events(self.tenant_a))
        self.assertNotIn('user_disabled', self.events(self.tenant_a))
        self.assertNotIn('user_enabled', self.events(self.tenant_a))
        self.assertNotIn('user_disabled', self.events(self.tenant_b))
        self.assertTrue(self.store.verify_audit_chain()['ok'])

    def test_weak_or_malformed_password_reset_is_rejected_without_side_effects(self):
        token, _ = self.store.authenticate('a@example.com', PASSWORD_A)
        for bad_password in ('short', '', None, 123456789012, 'x' * 4097):
            with self.assertRaises(AuthError) as exc:
                self.store.reset_password(self.tenant_a, 'a@example.com', bad_password)
            self.assertEqual(str(exc.exception),
                             'Password must be 12 characters or more and at most 4096 bytes')
        self.assertEqual(self.store.resolve_session(token)['user_id'], self.user_a)
        self.assertTrue(self.store.authenticate('a@example.com', PASSWORD_A)[0])
        self.assertNotIn('password_reset', self.events(self.tenant_a))

    def test_disabled_authenticate_uses_dummy_hash_generic_error_and_neutral_audit(self):
        self.store.disable_user(self.tenant_a, 'a@example.com')
        calls = []

        def fake_verify(password, stored):
            calls.append(stored)
            return False

        with patch('corridor_lifeline.tenant_auth._verify_password', side_effect=fake_verify):
            with self.assertRaises(AuthError) as exc:
                self.store.authenticate('a@example.com', PASSWORD_A)
        self.assertEqual(str(exc.exception), 'Invalid email or password')
        self.assertEqual(calls, [self.store._dummy_hash])
        audit = self.store.audit_for_tenant(self.tenant_a)
        failed = next(row for row in audit if row['event'] == 'login_failed')
        self.assertEqual(failed['detail'], 'credentials_rejected')
        self.assertNotIn('disabled', failed['detail'].lower())
        self.assertNotIn(PASSWORD_A, json.dumps(audit))
        self.assertTrue(self.store.verify_audit_chain()['ok'])

    def test_legacy_users_table_without_disabled_column_migrates_default_zero(self):
        legacy = Path(self.tmp.name) / 'legacy-auth.sqlite3'
        db = sqlite3.connect(str(legacy))
        db.executescript(
            "CREATE TABLE tenants(id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at REAL NOT NULL);"
            " CREATE TABLE users(id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id),"
            " email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'member',"
            " failed_attempts INTEGER NOT NULL DEFAULT 0, locked_until REAL NOT NULL DEFAULT 0,"
            " created_at REAL NOT NULL);"
            " CREATE TABLE sessions(token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),"
            " expires_at REAL NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);"
            " CREATE TABLE auth_audit(id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL,"
            " event TEXT NOT NULL, user_id TEXT, tenant_id TEXT, detail TEXT);")
        db.execute("INSERT INTO tenants VALUES('ten_old','Old',1.0)")
        db.execute("INSERT INTO users VALUES('usr_old','ten_old','old@example.com',?,'member',0,0,1.0)",
                   (tenant_auth._hash_password(PASSWORD_A, 1000),))
        db.execute("INSERT INTO auth_audit(at,event,user_id,tenant_id,detail)"
                   " VALUES(1.0,'user_created','usr_old','ten_old','')")
        db.commit()
        db.close()
        migrated = TenantAuthStore(str(legacy), iterations=1000)
        try:
            columns = {row[1] for row in migrated._db.execute('PRAGMA table_info(users)')}
            self.assertIn('disabled', columns)
            state = migrated._db.execute(
                "SELECT disabled FROM users WHERE id='usr_old'").fetchone()
            self.assertEqual(state['disabled'], 0)
            token, principal = migrated.authenticate('old@example.com', PASSWORD_A)
            self.assertEqual(principal['tenant_id'], 'ten_old')
            self.assertEqual(migrated.resolve_session(token)['user_id'], 'usr_old')
            result = migrated.disable_user('ten_old', 'old@example.com')
            self.assertEqual(result['sessions_revoked'], 1)
            self.assertTrue(migrated.verify_audit_chain()['ok'])
        finally:
            migrated.close()


class LifecycleCLITests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = self.tmp.name
        self.store = TenantAuthStore(str(Path(self.data_dir) / 'auth.sqlite3'), iterations=1000)
        self.addCleanup(self.store.close)
        self.tenant_a = self.store.create_tenant('Operator A')
        self.tenant_b = self.store.create_tenant('Operator B')
        self.user_a = self.store.create_user(self.tenant_a, 'a@example.com', PASSWORD_A, 'admin')
        self.user_b = self.store.create_user(self.tenant_b, 'b@example.com', PASSWORD_B, 'member')

    def run_cli(self, args, prompts=None):
        out, err = io.StringIO(), io.StringIO()
        prompts = [] if prompts is None else list(prompts)
        seen_prompts = []

        def hidden(prompt):
            seen_prompts.append(prompt)
            return prompts.pop(0)

        with redirect_stdout(out), redirect_stderr(err):
            with patch('corridor_lifeline.pilot_admin.getpass.getpass',
                       side_effect=hidden) as mock:
                if prompts is not None and len(args) >= 1:
                    try:
                        pilot_admin.main(args)
                    except SystemExit as exc:
                        return exc.code, out.getvalue(), err.getvalue(), mock.call_count, seen_prompts
                    return 0, out.getvalue(), err.getvalue(), mock.call_count, seen_prompts
                try:
                    pilot_admin.main(args)
                except SystemExit as exc:
                    return exc.code, out.getvalue(), err.getvalue(), mock.call_count, seen_prompts
        return 0, out.getvalue(), err.getvalue(), 0, seen_prompts

    def test_reset_password_cli_hidden_prompt_revokes_sessions_and_alias_works(self):
        token, _ = self.store.authenticate('a@example.com', PASSWORD_A)
        code, out, err, calls, prompts = self.run_cli(
            ['--data-dir', self.data_dir, 'reset-password', '--tenant-id', self.tenant_a,
             '--email', 'a@example.com'], [NEW_PASSWORD, NEW_PASSWORD])
        self.assertEqual(code, 0, err)
        self.assertEqual(calls, 2)
        self.assertTrue(all('password' in prompt.lower() for prompt in prompts))
        self.assertNotIn(NEW_PASSWORD, out + err)
        summary = json.loads(out.strip())
        self.assertEqual(summary, {'status': 'password_reset', 'user_id': self.user_a,
                                   'tenant_id': self.tenant_a, 'email': 'a@example.com',
                                   'sessions_revoked': 1})
        with self.assertRaises(AuthError):
            self.store.resolve_session(token)
        with self.assertRaises(AuthError):
            self.store.authenticate('a@example.com', PASSWORD_A)
        token2, _ = self.store.authenticate('a@example.com', NEW_PASSWORD)
        self.assertTrue(token2)
        self.assertNotIn(NEW_PASSWORD.encode(), Path(self.data_dir, 'auth.sqlite3').read_bytes())
        # change-password alias performs the same reset and revokes token2.
        code, out, err, calls, _ = self.run_cli(
            ['--data-dir', self.data_dir, 'change-password', '--tenant-id', self.tenant_a,
             '--email', 'a@example.com'], [NEW_PASSWORD_2, NEW_PASSWORD_2])
        self.assertEqual(code, 0, err)
        self.assertEqual(calls, 2)
        self.assertEqual(json.loads(out.strip())['status'], 'password_reset')
        self.assertEqual(json.loads(out.strip())['sessions_revoked'], 1)
        with self.assertRaises(AuthError):
            self.store.resolve_session(token2)
        self.assertTrue(self.store.authenticate('a@example.com', NEW_PASSWORD_2)[0])
        self.assertTrue(self.store.verify_audit_chain()['ok'])

    def test_reset_password_cli_mismatch_and_invalid_password_abort_without_changes(self):
        token, _ = self.store.authenticate('a@example.com', PASSWORD_A)
        code, out, err, calls, _ = self.run_cli(
            ['--data-dir', self.data_dir, 'reset-password', '--tenant-id', self.tenant_a,
             '--email', 'a@example.com'], [NEW_PASSWORD, NEW_PASSWORD_2])
        self.assertEqual(code, 2)
        self.assertEqual(calls, 2)
        self.assertIn('Passwords did not match', err)
        self.assertNotIn(NEW_PASSWORD, out + err)
        self.assertEqual(self.store.resolve_session(token)['user_id'], self.user_a)
        self.assertEqual(self.store.authenticate('a@example.com', PASSWORD_A)[1]['user_id'],
                         self.user_a)
        code, out, err, calls, _ = self.run_cli(
            ['--data-dir', self.data_dir, 'reset-password', '--tenant-id', self.tenant_a,
             '--email', 'a@example.com'], ['short', 'short'])
        self.assertEqual(code, 2)
        self.assertEqual(calls, 2)
        self.assertIn('12 characters', err)
        self.assertNotIn('short', out + err)
        self.assertEqual(self.store.resolve_session(token)['user_id'], self.user_a)
        self.assertTrue(self.store.authenticate('a@example.com', PASSWORD_A)[0])
        self.assertNotIn('password_reset', [row['event'] for row in
                                            self.store.audit_for_tenant(self.tenant_a)])

    def test_disable_enable_cli_and_cross_tenant_errors_are_generic(self):
        token_a, _ = self.store.authenticate('a@example.com', PASSWORD_A)
        token_b, _ = self.store.authenticate('b@example.com', PASSWORD_B)
        code, out, err, _, _ = self.run_cli(
            ['--data-dir', self.data_dir, 'disable-user', '--tenant-id', self.tenant_a,
             '--email', 'a@example.com'], None)
        self.assertEqual(code, 0, err)
        summary = json.loads(out.strip())
        self.assertEqual(summary['status'], 'disabled')
        self.assertEqual(summary['sessions_revoked'], 1)
        self.assertFalse(summary['already_disabled'])
        self.assertNotIn(PASSWORD_A, out + err)
        with self.assertRaises(AuthError):
            self.store.resolve_session(token_a)
        with self.assertRaises(AuthError) as disabled_exc:
            self.store.authenticate('a@example.com', PASSWORD_A)
        self.assertEqual(str(disabled_exc.exception), 'Invalid email or password')
        # Second disable is idempotent and reports already_disabled.
        code, out, err, _, _ = self.run_cli(
            ['--data-dir', self.data_dir, 'disable-user', '--tenant-id', self.tenant_a,
             '--email', 'a@example.com'], None)
        self.assertEqual(code, 0, err)
        self.assertTrue(json.loads(out.strip())['already_disabled'])
        self.assertEqual(json.loads(out.strip())['sessions_revoked'], 0)
        # Re-enable restores login; a second enable reports already_enabled.
        code, out, err, _, _ = self.run_cli(
            ['--data-dir', self.data_dir, 'enable-user', '--tenant-id', self.tenant_a,
             '--email', 'a@example.com'], None)
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out.strip())['status'], 'enabled')
        self.assertFalse(json.loads(out.strip())['already_enabled'])
        self.assertTrue(self.store.authenticate('a@example.com', PASSWORD_A)[0])
        code, out, err, _, _ = self.run_cli(
            ['--data-dir', self.data_dir, 'enable-user', '--tenant-id', self.tenant_a,
             '--email', 'a@example.com'], None)
        self.assertEqual(code, 0, err)
        self.assertTrue(json.loads(out.strip())['already_enabled'])
        # Cross-tenant / unknown targets fail identically without changing tenant B.
        cross_commands = [
            (['--data-dir', self.data_dir, 'disable-user', '--tenant-id', self.tenant_a],
             ['--email', 'b@example.com'], None),
            (['--data-dir', self.data_dir, 'enable-user', '--tenant-id', self.tenant_a],
             ['--email', 'b@example.com'], None),
            (['--data-dir', self.data_dir, 'reset-password', '--tenant-id', self.tenant_a],
             ['--email', 'b@example.com'], [NEW_PASSWORD, NEW_PASSWORD]),
            (['--data-dir', self.data_dir, 'disable-user', '--tenant-id', self.tenant_a],
             ['--email', 'missing@example.com'], None),
        ]
        for base_args, tail, prompts in cross_commands:
            code, out, err, calls, _ = self.run_cli(base_args + tail, prompts)
            self.assertEqual(code, 2, (tail, err))
            self.assertEqual(out, '')
            self.assertIn('Not changed: User not found', err)
            self.assertNotIn(PASSWORD_B, err + out)
            self.assertNotIn(NEW_PASSWORD, err + out)
            if prompts is not None:
                self.assertEqual(calls, 2)
        self.assertEqual(self.store.resolve_session(token_b)['user_id'], self.user_b)
        self.assertEqual(self.store.authenticate('b@example.com', PASSWORD_B)[1]['tenant_id'],
                         self.tenant_b)
        state_b = self.store._db.execute(
            'SELECT disabled, failed_attempts, locked_until FROM users WHERE id=?',
            (self.user_b,)).fetchone()
        self.assertEqual((state_b['disabled'], state_b['failed_attempts'],
                          state_b['locked_until']), (0, 0, 0))
        self.assertNotIn('password_reset', [row['event'] for row in
                                            self.store.audit_for_tenant(self.tenant_b)])
        self.assertTrue(self.store.verify_audit_chain()['ok'])


class LifecycleHTTPIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(self.tmp.name, '', auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()

        def stop():
            self.server.shutdown()
            self.server.server_close()
            thread.join(timeout=5)

        self.addCleanup(stop)
        self.port = self.server.server_port
        self.base = f'http://127.0.0.1:{self.port}'
        self.tenant_a = self.service.auth.create_tenant('Operator A')
        self.tenant_b = self.service.auth.create_tenant('Operator B')
        self.service.auth.create_user(self.tenant_a, 'a@example.com', PASSWORD_A, 'admin')
        self.service.auth.create_user(self.tenant_b, 'b@example.com', PASSWORD_B, 'member')

    def request(self, method, path, *, body=None, cookie='', csrf=True):
        headers = {'Origin': self.base}
        if csrf:
            headers['X-AtlasIQ-Token'] = self.service.csrf
        if cookie:
            headers['Cookie'] = cookie
        payload = None
        if body is not None:
            payload = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        connection = HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            connection.request(method, path, body=payload, headers=headers)
            response = connection.getresponse()
            data = response.read()
            response_headers = {key: value for key, value in response.getheaders()}
            status = response.status
        finally:
            connection.close()
        parsed = json.loads(data.decode('utf-8')) if data else None
        return status, parsed, response_headers

    def login(self, email, password):
        return self.request('POST', '/api/pilot/login', body={'email': email, 'password': password},
                            cookie='')

    def cli(self, args, prompts=None):
        out, err = io.StringIO(), io.StringIO()
        prompts = list(prompts or [])
        with redirect_stdout(out), redirect_stderr(err):
            with patch('corridor_lifeline.pilot_admin.getpass.getpass',
                       side_effect=lambda _prompt: prompts.pop(0)):
                try:
                    pilot_admin.main(['--data-dir', self.tmp.name] + args)
                    return 0, out.getvalue(), err.getvalue()
                except SystemExit as exc:
                    return exc.code, out.getvalue(), err.getvalue()

    @staticmethod
    def visible(payload):
        return {key: value for key, value in payload.items() if key != 'request_id'}

    def test_http_login_session_and_live_cli_lifecycle_end_to_end(self):
        status, payload, headers = self.login('a@example.com', PASSWORD_A)
        self.assertEqual(status, 200, payload)
        cookie = headers['Set-Cookie'].split(';', 1)[0]
        self.assertEqual(self.request('GET', '/api/pilot/session', cookie=cookie)[0], 200)
        # Disable through operator CLI while HTTP service is live.
        code, out, err = self.cli(['disable-user', '--tenant-id', self.tenant_a,
                                   '--email', 'a@example.com'])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out.strip())['status'], 'disabled')
        self.assertEqual(self.request('GET', '/api/pilot/session', cookie=cookie)[0], 401)
        self.assertEqual(self.request('GET', '/api/pilot/sites', cookie=cookie)[0], 401)
        correct = self.login('a@example.com', PASSWORD_A)
        wrong = self.login('a@example.com', 'wrong-password-1')
        unknown = self.login('nobody@example.com', 'wrong-password-1')
        self.assertEqual(correct[0], 401)
        self.assertEqual(wrong[0], 401)
        self.assertEqual(unknown[0], 401)
        self.assertEqual(self.visible(correct[1]), self.visible(wrong[1]))
        self.assertEqual(self.visible(correct[1]), self.visible(unknown[1]))
        self.assertEqual(self.visible(correct[1]), {'error': 'Invalid email or password'})
        for response in (correct, wrong, unknown):
            self.assertNotIn('Set-Cookie', response[2])
        # Tenant B login is unaffected by tenant A disable.
        status, payload, headers_b = self.login('b@example.com', PASSWORD_B)
        self.assertEqual(status, 200, payload)
        cookie_b = headers_b['Set-Cookie'].split(';', 1)[0]
        self.assertEqual(self.request('GET', '/api/pilot/session', cookie=cookie_b)[0], 200)
        # Enable through CLI; old cookie stays revoked, a fresh login works.
        code, out, err = self.cli(['enable-user', '--tenant-id', self.tenant_a,
                                   '--email', 'a@example.com'])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out.strip())['status'], 'enabled')
        self.assertEqual(self.request('GET', '/api/pilot/session', cookie=cookie)[0], 401)
        status, payload, headers = self.login('a@example.com', PASSWORD_A)
        self.assertEqual(status, 200, payload)
        revived_cookie = headers['Set-Cookie'].split(';', 1)[0]
        self.assertEqual(self.request('GET', '/api/pilot/session', cookie=revived_cookie)[0], 200)
        # Operator reset password via CLI revokes revived session and changes login.
        code, out, err = self.cli(['reset-password', '--tenant-id', self.tenant_a,
                                   '--email', 'a@example.com'], [NEW_PASSWORD, NEW_PASSWORD])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out.strip())['status'], 'password_reset')
        self.assertNotIn(NEW_PASSWORD, out + err)
        self.assertEqual(self.request('GET', '/api/pilot/session', cookie=revived_cookie)[0], 401)
        self.assertEqual(self.login('a@example.com', PASSWORD_A)[0], 401)
        status, payload, headers = self.login('a@example.com', NEW_PASSWORD)
        self.assertEqual(status, 200, payload)
        self.assertEqual(self.request('GET', '/api/pilot/session',
                                      cookie=headers['Set-Cookie'].split(';', 1)[0])[0], 200)
        # Tenant B's existing session remains valid throughout A's lifecycle ops.
        self.assertEqual(self.request('GET', '/api/pilot/session', cookie=cookie_b)[0], 200)
        self.assertTrue(self.service.auth.verify_audit_chain()['ok'])


if __name__ == '__main__':
    unittest.main()

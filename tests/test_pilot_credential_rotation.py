"""Synthetic tests for forced first-login credential rotation (A301).

Temp private SQLite data directories only; no real credentials. Covers the
A296-provisioned one-time credential flagged must-rotate, session blocking,
current-credential requirement, hash-at-rest/no-log/no-error-secret behavior,
old-credential rejection after rotation, tenant-scoped state, persistence
across reopen, storage-file preservation and clear safe errors.
"""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline.pilot_credential_rotation import (
    CredentialRotationError,
    CredentialRotationStore,
)
from corridor_lifeline.pilot_tenant_provisioning import TenantProvisioner
from corridor_lifeline.tenant_auth import AuthError, TenantAuthStore

EMAIL_A = 'synthetic.a301.admin@example.invalid'
EMAIL_B = 'synthetic.a301.second@example.invalid'
TENANT_A_NAME = 'Synthetic A301 Credential Rotation A'
TENANT_B_NAME = 'Synthetic A301 Credential Rotation B'
OLD_CREDENTIAL = 'otc_Synthetic-A301-Old-Provisioned-Credential-9f3a'
NEW_CREDENTIAL = 'Synthetic-A301-New-Rotation-Credential-8e2b!'
WRONG_CREDENTIAL = 'Synthetic-A301-Wrong-Credential-7d1c'
ALL_TEST_SECRETS = (OLD_CREDENTIAL, NEW_CREDENTIAL, WRONG_CREDENTIAL)


def provision_user(data_dir, tenant_name, email):
    with TenantProvisioner(data_dir, auth_iterations=1000) as provisioner:
        result = provisioner.provision(tenant_name, email)
    return result


class CredentialRotationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name) / 'private-auth'
        self.clock = [1000.0]
        self.created = provision_user(self.data_dir, TENANT_A_NAME, EMAIL_A)
        self.tenant_id = self.created['tenant_id']
        self.user_id = self.created['user_id']
        self.old_credential = self.created['one_time_credential']
        self.rotation = CredentialRotationStore(
            self.data_dir, auth_iterations=1000, now=lambda: self.clock[0])
        self.addCleanup(self.rotation.close)

    def tick(self, seconds=1):
        self.clock[0] += seconds

    def raw_status(self, tenant_id=None, user_id=None):
        tenant_id = self.tenant_id if tenant_id is None else tenant_id
        user_id = self.user_id if user_id is None else user_id
        return self.rotation.rotation_status(tenant_id, user_id)

    def assert_secret_free(self, value):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        for secret in ALL_TEST_SECRETS:
            self.assertNotIn(secret, text)
        self.assertNotIn(self.old_credential, text)

    def test_provisioned_credential_flagged_blocks_session_and_rotates_cleanly(self):
        self.assertEqual(sorted(p.name for p in self.data_dir.iterdir()),
                         ['auth.sqlite3'])
        self.assertIsNone(self.raw_status())
        self.assertFalse(self.rotation.is_rotation_required(
            self.tenant_id, self.user_id))
        flagged = self.rotation.flag_must_rotate(self.tenant_id, self.user_id)
        self.assertEqual((flagged['tenant_id'], flagged['user_id']), (
            self.tenant_id, self.user_id))
        self.assertTrue(flagged['must_rotate'])
        self.assertEqual(flagged['flagged_at'], 1000.0)
        self.assertIsNone(flagged['rotated_at'])
        self.assertTrue(self.rotation.is_rotation_required(
            self.tenant_id, self.user_id))
        self.assertEqual(self.raw_status(), flagged)
        self.assertEqual(sorted(p.name for p in self.data_dir.iterdir()),
                         ['auth.sqlite3'])

        # A flagged credential may prove validity but yields no usable session.
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            pending = self.rotation.authenticate(EMAIL_A, self.old_credential)
        self.assertEqual(pending['status'], 'rotation_required')
        self.assertTrue(pending['rotation_required'])
        self.assertNotIn('token', pending)
        self.assertEqual((pending['tenant_id'], pending['user_id'],
                          pending['email'], pending['role']),
                         (self.tenant_id, self.user_id, EMAIL_A, 'admin'))
        self.assert_secret_free(pending)
        self.assertEqual(out.getvalue() + err.getvalue(), '')
        with sqlite3.connect(str(self.data_dir / 'auth.sqlite3')) as db:
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM sessions WHERE revoked=0').fetchone()[0], 0)
            old_hash = db.execute(
                'SELECT password_hash FROM users WHERE id=?',
                (self.user_id,)).fetchone()[0]

        # A pre-existing session (if one existed) is invalidated on rotation.
        direct = TenantAuthStore(str(self.data_dir / 'auth.sqlite3'), iterations=1000)
        try:
            preexisting_token, _ = direct.authenticate(EMAIL_A, self.old_credential)
        finally:
            direct.close()

        # Rotation requires the current credential; wrong value changes nothing.
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            with self.assertRaises(CredentialRotationError) as wrong:
                self.rotation.rotate_credential(
                    self.tenant_id, EMAIL_A, WRONG_CREDENTIAL, NEW_CREDENTIAL)
        self.assertEqual(str(wrong.exception), 'Current credential is not valid')
        self.assert_secret_free(str(wrong.exception))
        self.assertEqual(out.getvalue() + err.getvalue(), '')
        self.assertEqual(self.raw_status()['must_rotate'], True)
        with sqlite3.connect(str(self.data_dir / 'auth.sqlite3')) as db:
            self.assertEqual(db.execute(
                'SELECT password_hash FROM users WHERE id=?',
                (self.user_id,)).fetchone()[0], old_hash)

        # Weak/same/non-string new credentials fail clearly with no secret echo.
        bad_new = [
            ('short', 'New credential must be 12 characters or more and at most 4096 bytes'),
            ('x' * 4097, 'New credential must be 12 characters or more and at most 4096 bytes'),
            (123456789012, 'New credential must be 12 characters or more and at most 4096 bytes'),
            (self.old_credential, 'New credential must differ from the current credential'),
        ]
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            for bad, message in bad_new:
                with self.assertRaises(CredentialRotationError) as exc:
                    self.rotation.rotate_credential(
                        self.tenant_id, EMAIL_A, self.old_credential, bad)
                self.assertEqual(str(exc.exception), message)
                self.assertNotIn(self.old_credential, str(exc.exception))
        self.assertEqual(out.getvalue() + err.getvalue(), '')
        self.assertTrue(self.rotation.is_rotation_required(
            self.tenant_id, self.user_id))

        self.tick(5)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rotated = self.rotation.rotate_credential(
                self.tenant_id, EMAIL_A, self.old_credential, NEW_CREDENTIAL)
        self.assertEqual(rotated['status'], 'rotated')
        self.assertFalse(rotated['rotation_required'])
        self.assertEqual((rotated['tenant_id'], rotated['user_id'],
                          rotated['email']), (self.tenant_id, self.user_id, EMAIL_A))
        self.assertGreaterEqual(rotated['sessions_revoked'], 1)
        self.assertEqual(rotated['rotated_at'], 1005.0)
        self.assertNotIn('token', rotated)
        self.assert_secret_free(rotated)
        self.assertEqual(out.getvalue() + err.getvalue(), '')
        status = self.raw_status()
        self.assertEqual((status['must_rotate'], status['rotated_at']),
                         (False, 1005.0))
        self.assertFalse(self.rotation.is_rotation_required(
            self.tenant_id, self.user_id))

        # All sessions active before/at rotation are revoked immediately.
        with sqlite3.connect(str(self.data_dir / 'auth.sqlite3')) as db:
            sessions_after_rotation = db.execute(
                'SELECT token_hash, revoked FROM sessions').fetchall()
        self.assertTrue(sessions_after_rotation)
        self.assertTrue(all(row[1] == 1 for row in sessions_after_rotation))

        # Old credential rejected after rotation; new one authenticates normally.
        with self.assertRaises(AuthError) as old_exc:
            self.rotation.authenticate(EMAIL_A, self.old_credential)
        self.assertEqual(str(old_exc.exception), 'Invalid email or password')
        self.assertNotIn(self.old_credential, str(old_exc.exception))
        authenticated = self.rotation.authenticate(EMAIL_A, NEW_CREDENTIAL)
        self.assertEqual(authenticated['status'], 'authenticated')
        self.assertFalse(authenticated['rotation_required'])
        self.assertTrue(authenticated['token'])
        self.assertEqual(authenticated['principal']['user_id'], self.user_id)
        self.assert_secret_free({k: v for k, v in authenticated.items() if k != 'token'})
        checker = TenantAuthStore(str(self.data_dir / 'auth.sqlite3'), iterations=1000)
        try:
            with self.assertRaises(AuthError):
                checker.resolve_session(preexisting_token)
        finally:
            checker.close()

        # Hash at rest is PBKDF2, no plaintext credential in DB/rows/metadata.
        raw_bytes = (self.data_dir / 'auth.sqlite3').read_bytes().decode('latin-1')
        with sqlite3.connect(str(self.data_dir / 'auth.sqlite3')) as db:
            password_hash = db.execute(
                'SELECT password_hash FROM users WHERE id=?',
                (self.user_id,)).fetchone()[0]
            columns = [row[1] for row in db.execute(
                'PRAGMA table_info(tenant_credential_rotation)')]
            rows = [repr(tuple(row)) for row in db.execute(
                'SELECT * FROM tenant_credential_rotation')]
        self.assertTrue(password_hash.startswith('pbkdf2_sha256$'))
        self.assertNotIn(self.old_credential, password_hash)
        self.assertNotIn(NEW_CREDENTIAL, password_hash)
        self.assertEqual(columns, [
            'tenant_id', 'user_id', 'must_rotate', 'flagged_at', 'rotated_at'])
        self.assertFalse(any(name in columns for name in (
            'password', 'credential', 'secret', 'hash')))
        for secret in ALL_TEST_SECRETS:
            self.assertNotIn(secret, raw_bytes)
            self.assertNotIn(secret, '\n'.join(rows))
        self.assert_secret_free(rows)

        # State and credential behavior survive close/reopen.
        self.rotation.close()
        reopened = CredentialRotationStore(
            self.data_dir, auth_iterations=1000, now=lambda: self.clock[0])
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.rotation_status(self.tenant_id, self.user_id),
                         {'tenant_id': self.tenant_id, 'user_id': self.user_id,
                          'must_rotate': False, 'flagged_at': 1000.0,
                          'rotated_at': 1005.0})
        with self.assertRaises(AuthError):
            reopened.authenticate(EMAIL_A, self.old_credential)
        again = reopened.authenticate(EMAIL_A, NEW_CREDENTIAL)
        self.assertEqual(again['status'], 'authenticated')
        self.assertTrue(again['token'])

    def test_rotation_state_is_tenant_scoped_and_survives_reopen(self):
        other = provision_user(self.data_dir, TENANT_B_NAME, EMAIL_B)
        tenant_b = other['tenant_id']
        user_b = other['user_id']
        cred_b = other['one_time_credential']
        self.rotation.flag_must_rotate(self.tenant_id, self.user_id)
        self.assertIsNone(self.rotation.rotation_status(tenant_b, self.user_id))
        self.assertFalse(self.rotation.is_rotation_required(tenant_b, self.user_id))
        with self.assertRaises(CredentialRotationError) as cross_flag:
            self.rotation.flag_must_rotate(tenant_b, self.user_id)
        self.assertEqual(str(cross_flag.exception), 'User not found')
        with self.assertRaises(CredentialRotationError) as cross_rotate:
            self.rotation.rotate_credential(
                tenant_b, EMAIL_A, self.old_credential, NEW_CREDENTIAL)
        self.assertEqual(str(cross_rotate.exception), 'User not found')
        self.assert_secret_free(str(cross_rotate.exception))
        self.assertTrue(self.rotation.is_rotation_required(
            self.tenant_id, self.user_id))
        # Tenant B has no rotation flag and authenticates normally.
        normal_b = self.rotation.authenticate(EMAIL_B, cred_b)
        self.assertEqual(normal_b['status'], 'authenticated')
        self.assertFalse(normal_b['rotation_required'])
        self.assertEqual(normal_b['principal']['tenant_id'], tenant_b)
        self.assertNotIn(self.tenant_id, json.dumps(normal_b, default=str))

        # Close/reopen keeps A flagged and B unaffected without leaking A state.
        self.rotation.close()
        reopened = CredentialRotationStore(
            self.data_dir, auth_iterations=1000, now=lambda: self.clock[0])
        self.addCleanup(reopened.close)
        self.assertTrue(reopened.is_rotation_required(self.tenant_id, self.user_id))
        self.assertIsNone(reopened.rotation_status(tenant_b, self.user_id))
        self.assertFalse(reopened.is_rotation_required(tenant_b, self.user_id))
        self.assertEqual(
            reopened.authenticate(EMAIL_A, self.old_credential)['status'],
            'rotation_required')
        self.assertEqual(
            reopened.authenticate(EMAIL_B, cred_b)['status'], 'authenticated')
        self.tick()
        rotated = reopened.rotate_credential(
            self.tenant_id, EMAIL_A, self.old_credential, NEW_CREDENTIAL)
        self.assertEqual(rotated['tenant_id'], self.tenant_id)
        self.assertNotIn(tenant_b, json.dumps(rotated, default=str))
        self.assertNotIn(user_b, json.dumps(rotated, default=str))
        self.assertTrue(reopened.rotation_status(
            self.tenant_id, self.user_id)['rotated_at'])
        self.assertIsNone(reopened.rotation_status(tenant_b, self.user_id))

        # Reopen again after rotation: A old rejected/new works; B still normal.
        reopened.close()
        final = CredentialRotationStore(
            self.data_dir, auth_iterations=1000, now=lambda: self.clock[0])
        self.addCleanup(final.close)
        self.assertFalse(final.is_rotation_required(self.tenant_id, self.user_id))
        with self.assertRaises(AuthError):
            final.authenticate(EMAIL_A, self.old_credential)
        self.assertEqual(
            final.authenticate(EMAIL_A, NEW_CREDENTIAL)['status'], 'authenticated')
        self.assertEqual(
            final.authenticate(EMAIL_B, cred_b)['status'], 'authenticated')
        self.assertEqual(sorted(p.name for p in self.data_dir.iterdir()),
                         ['auth.sqlite3'])

    def test_invalid_inputs_fail_clearly_before_writing_and_no_secret_echo(self):
        fresh = Path(self.tmp.name) / 'never-created'
        rotation = CredentialRotationStore(fresh, auth_iterations=1000)
        self.addCleanup(rotation.close)
        for bad in (None, '', ' ten', 'ten ', 123, 'x' * 201, 'ten\n', []):
            self.assertIsNone(rotation.rotation_status(bad, 'usr_x'))
            self.assertIsNone(rotation.rotation_status('ten_x', bad))
            with self.assertRaises(CredentialRotationError):
                rotation.flag_must_rotate(bad, 'usr_x')
            with self.assertRaises(CredentialRotationError):
                rotation.flag_must_rotate('ten_x', bad)
            with self.assertRaises(CredentialRotationError):
                rotation.rotate_credential(
                    bad, EMAIL_A, OLD_CREDENTIAL, NEW_CREDENTIAL)
        for bad_email in (None, '', 'not-an-email', 'a@b', 123,
                          'line\nbreak@example.invalid'):
            with self.assertRaises(CredentialRotationError) as exc:
                rotation.rotate_credential(
                    'ten_x', bad_email, OLD_CREDENTIAL, NEW_CREDENTIAL)
            self.assertEqual(str(exc.exception), 'A valid email is required')
            self.assertNotIn(OLD_CREDENTIAL, str(exc.exception))
        for bad_new in (None, 123, '', 'short', 'x' * 4097):
            with self.assertRaises(CredentialRotationError) as exc:
                rotation.rotate_credential(
                    'ten_x', EMAIL_A, OLD_CREDENTIAL, bad_new)
            self.assertEqual(
                str(exc.exception),
                'New credential must be 12 characters or more and at most 4096 bytes')
            self.assertNotIn(OLD_CREDENTIAL, str(exc.exception))
        with self.assertRaises(CredentialRotationError) as exc:
            rotation.rotate_credential('ten_x', EMAIL_A, None, NEW_CREDENTIAL)
        self.assertEqual(str(exc.exception), 'Current credential is not valid')
        self.assertFalse(fresh.exists())
        self.assertEqual(sorted(p.name for p in self.tmp and Path(self.tmp.name).iterdir()),
                         ['private-auth'])

        # Valid-looking unknown tenant/user gets a generic, non-leaking error.
        with self.assertRaises(CredentialRotationError) as unknown:
            rotation.flag_must_rotate('ten_missing', 'usr_missing')
        self.assertEqual(str(unknown.exception), 'User not found')
        self.assertNotIn('ten_missing', str(unknown.exception))
        self.assertNotIn('usr_missing', str(unknown.exception))

    def test_direct_tenant_user_rotation_requires_current_and_is_tenant_scoped(self):
        direct_dir = Path(self.tmp.name) / 'direct-auth'
        store = TenantAuthStore(str(direct_dir / 'auth.sqlite3'), iterations=1000)
        try:
            tenant = store.create_tenant('Synthetic Direct Tenant')
            password = 'Synthetic-Direct-Old-Credential-4a5b'
            user_id = store.create_user(
                tenant, 'direct.a301@example.invalid', password, 'member')
        finally:
            store.close()
        rotation = CredentialRotationStore(direct_dir, auth_iterations=1000)
        self.addCleanup(rotation.close)
        new_password = 'Synthetic-Direct-New-Credential-6c7d!'
        with self.assertRaises(CredentialRotationError) as wrong:
            rotation.rotate_credential(
                tenant, 'direct.a301@example.invalid', WRONG_CREDENTIAL, new_password)
        self.assertEqual(str(wrong.exception), 'Current credential is not valid')
        self.assertNotIn(WRONG_CREDENTIAL, str(wrong.exception))
        self.assertNotIn(password, str(wrong.exception))
        result = rotation.rotate_credential(
            tenant, 'direct.a301@example.invalid', password, new_password)
        self.assertEqual(result['status'], 'rotated')
        self.assertEqual(result['user_id'], user_id)
        self.assertEqual(result['rotation_required'], False)
        self.assertNotIn(password, json.dumps(result))
        self.assertNotIn(new_password, json.dumps(result))
        with self.assertRaises(AuthError):
            rotation.authenticate('direct.a301@example.invalid', password)
        self.assertEqual(
            rotation.authenticate('direct.a301@example.invalid', new_password)['status'],
            'authenticated')
        status = rotation.rotation_status(tenant, user_id)
        self.assertEqual(status['must_rotate'], False)
        self.assertIsNotNone(status['rotated_at'])

    def test_provisioning_flag_alias_and_repeated_rotation_state_transitions(self):
        flagged = self.rotation.flag_provisioned_credential(
            self.tenant_id, self.user_id)
        self.assertTrue(flagged['must_rotate'])
        self.assertEqual(self.rotation.authenticate(
            EMAIL_A, self.old_credential)['status'], 'rotation_required')
        first = self.rotation.rotate_credential(
            self.tenant_id, EMAIL_A, self.old_credential, NEW_CREDENTIAL)
        self.assertEqual(first['status'], 'rotated')
        second_credential = 'Synthetic-A301-Second-New-Credential-5b6c!'
        self.tick(10)
        self.rotation.flag_must_rotate(self.tenant_id, self.user_id)
        self.assertEqual(self.rotation.authenticate(
            EMAIL_A, NEW_CREDENTIAL)['status'], 'rotation_required')
        second = self.rotation.rotate_credential(
            self.tenant_id, EMAIL_A, NEW_CREDENTIAL, second_credential)
        self.assertEqual(second['status'], 'rotated')
        self.assertEqual(second['rotated_at'], 1010.0)
        with self.assertRaises(AuthError):
            self.rotation.authenticate(EMAIL_A, NEW_CREDENTIAL)
        self.assertEqual(self.rotation.authenticate(
            EMAIL_A, second_credential)['status'], 'authenticated')
        self.assert_secret_free(json.dumps(second, default=str))


if __name__ == '__main__':
    unittest.main()

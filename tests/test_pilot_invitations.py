"""Synthetic tests for tenant-scoped pilot invitation backend (A316).

Temp SQLite ``auth.sqlite3`` files and injected deterministic clocks only; no
real credentials, actual email sending, network, provider or deployment calls.
Proves:
- issue returns a high-entropy one-time invite token; only a SHA-256 hash is
  stored (no plaintext column/value/raw DB bytes), and public metadata plus
  every later get/list/verify/accept/revoke result never contains token/hash;
- expiry boundaries, single-use atomic accept, read-only verify, role binding
  (admin/member), optional account creation through TenantAuthStore using only
  the invitation's bound tenant/email/role, and no actual email sender;
- idempotent revoke, accepted-revoke refusal, tenant A/B isolation for
  issue/get/list/revoke/accept/verify, disabled A296 tenant_access_state;
- validation, persistence across reopen, concurrent single-use (exactly one
  winner), private 0600/0700 file mode and secret-free errors.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_invitations
from corridor_lifeline.pilot_invitations import (
    ALLOWED_ROLES,
    InvitationAuthError,
    InvitationError,
    InvitationStateError,
    InvitationStorageError,
    InvitationValidationError,
    TenantInvitationStore,
)
from corridor_lifeline.tenant_auth import AuthError, TenantAuthStore

T0 = 1_800_000_000.0
TOKEN_RE = re.compile(
    r'^atli_inv_[0-9a-f]{24}\.[A-Za-z0-9_-]{43}$')


class PilotInvitationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.auth_path = self.root / 'auth.sqlite3'
        self.auth = TenantAuthStore(self.auth_path, iterations=1000)
        self.addCleanup(self.auth.close)
        self.tenant_a = self.auth.create_tenant('A316 Synthetic Alpha')
        self.tenant_b = self.auth.create_tenant('A316 Synthetic Bravo')
        self.clock = [T0]
        self.store = TenantInvitationStore(self.root, now=lambda: self.clock[0])
        self.addCleanup(self.store.close)

    def _issue(self, tenant_id=None, *, email='invitee@example.invalid',
               role='member', **kwargs):
        return self.store.issue_invitation(
            tenant_id or self.tenant_a, email=email, role=role, **kwargs)

    def _token_parts(self, token):
        prefix = pilot_invitations.INVITE_PREFIX
        invite_id, secret = token[len(prefix):].split('.', 1)
        return invite_id, secret

    def _assert_no_secret(self, value, token):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        _invite_id, secret = self._token_parts(token)
        self.assertNotIn(token, text)
        self.assertNotIn(secret, text)
        self.assertNotIn('token_hash', text)
        self.assertNotIn('invite_token', text)

    def test_issue_hashed_one_time_verify_role_binding_and_single_use(self):
        result = self._issue(
            email='New.Admin@Example.Invalid', role='admin',
            expires_in_days=1, actor='a316-admin@example.invalid')
        self.assertEqual(set(result), {'invite_token', 'invitation'})
        token = result['invite_token']
        public = result['invitation']
        self.assertRegex(token, TOKEN_RE)
        invite_id, secret = self._token_parts(token)
        self.assertEqual(public['invite_id'], invite_id)
        self.assertEqual(public['tenant_id'], self.tenant_a)
        self.assertEqual(public['email'], 'new.admin@example.invalid')
        self.assertEqual(public['role'], 'admin')
        self.assertEqual(public['created_at'], T0)
        self.assertEqual(public['created_by'], 'a316-admin@example.invalid')
        self.assertEqual(public['expires_at'], T0 + 86400.0)
        self.assertIsNone(public['accepted_at'])
        self.assertIsNone(public['accepted_user_id'])
        self.assertIsNone(public['revoked_at'])
        self.assertIsNone(public['revoked_by'])
        self.assertEqual(public['status'], 'active')
        self._assert_no_secret(public, token)

        # Storage has only a SHA-256 hash; no plaintext token column/bytes.
        connection = sqlite3.connect(self.auth_path)
        connection.row_factory = sqlite3.Row
        try:
            columns = [row['name'] for row in connection.execute(
                'PRAGMA table_info(tenant_invitations)').fetchall()]
            self.assertIn('token_hash', columns)
            self.assertNotIn('invite_token', columns)
            self.assertNotIn('token', columns)
            self.assertNotIn('secret', columns)
            row = connection.execute(
                'SELECT * FROM tenant_invitations WHERE invite_id=?',
                (invite_id,)).fetchone()
            self.assertIsNotNone(row)
            row_dict = dict(row)
        finally:
            connection.close()
        expected_hash = hashlib.sha256(token.encode('utf-8')).hexdigest()
        self.assertEqual(row_dict['token_hash'], expected_hash)
        self.assertRegex(row_dict['token_hash'], r'^[0-9a-f]{64}$')
        self.assertNotEqual(row_dict['token_hash'], token)
        self.assertNotEqual(row_dict['token_hash'], secret)
        row_text = json.dumps(row_dict, sort_keys=True, default=str)
        self.assertNotIn(token, row_text)
        self.assertNotIn(secret, row_text)
        raw_db = self.auth_path.read_bytes()
        self.assertNotIn(token.encode('utf-8'), raw_db)
        self.assertNotIn(secret.encode('utf-8'), raw_db)
        self.assertEqual(stat.S_IMODE(os.stat(self.auth_path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode), 0o700)

        # get/list are own-tenant public-only; verify is read-only.
        self.assertEqual(self.store.get_invitation(self.tenant_a, invite_id),
                         public)
        self.assertEqual(self.store.list_invitations(self.tenant_a), [public])
        self.assertEqual(self.store.list_invitations(self.tenant_b), [])
        self.assertIsNone(self.store.get_invitation(self.tenant_b, invite_id))
        self.assertEqual(self.store.verify_invitation(token), public)
        self.assertEqual(self.store.verify_invitation(token), public)
        self.assertEqual(self.store.get_invitation(self.tenant_a, invite_id),
                         public)

        # Malformed/wrong/unknown tokens are generic and secret-free.
        bad_tokens = [
            None, '', 123, 'not-a-token', token + 'x',
            token[:-1] + ('A' if token[-1] != 'A' else 'B'),
            token.replace(invite_id, 'inv_' + '0' * 24),
            token.replace(secret, secret[:-1] + (
                'A' if secret[-1] != 'A' else 'B')),
            'atli_inv_' + 'a' * 24 + '.' + 'b' * 43,
        ]
        for bad in bad_tokens:
            with self.subTest(bad=bad):
                with self.assertRaises(InvitationAuthError) as caught:
                    self.store.verify_invitation(bad)
                self.assertEqual(str(caught.exception),
                                 'Invalid or expired invitation')
                if isinstance(bad, str):
                    self.assertNotIn(token, str(caught.exception))
                    self.assertNotIn(secret, str(caught.exception))

        # Accept consumes once atomically; second accept is generic failure.
        self.clock[0] = T0 + 10
        accepted = self.store.accept_invitation(token)
        self.assertEqual(accepted['status'], 'accepted')
        self.assertEqual(accepted['tenant_id'], self.tenant_a)
        self.assertEqual(accepted['email'], 'new.admin@example.invalid')
        self.assertEqual(accepted['role'], 'admin')
        self.assertEqual(accepted['accepted_at'], T0 + 10)
        self.assertIsNone(accepted['accepted_user_id'])
        self._assert_no_secret(accepted, token)
        with self.assertRaises(InvitationAuthError):
            self.store.verify_invitation(token)
        with self.assertRaises(InvitationAuthError):
            self.store.accept_invitation(token)
        self.assertEqual(self.store.get_invitation(self.tenant_a, invite_id)
                         ['status'], 'accepted')
        with self.assertRaises(InvitationStateError) as caught:
            self.store.revoke_invitation(self.tenant_a, invite_id)
        self.assertEqual(str(caught.exception),
                         'Accepted invitation cannot be revoked')
        self._assert_no_secret(str(caught.exception), token)
        self._assert_no_secret(self.store.list_invitations(self.tenant_a), token)

    def test_accept_with_auth_binds_tenant_email_and_role_single_use(self):
        admin_invite = self._issue(
            email='a316-bound-admin@example.invalid', role='admin',
            expires_in_days=1, actor='issuer@example.invalid')
        password = 'Synthetic-A316-Password-9f3a'
        accepted = self.store.accept_invitation(
            admin_invite['invite_token'], password=password, auth=self.auth)
        self.assertEqual(accepted['status'], 'accepted')
        self.assertEqual(accepted['tenant_id'], self.tenant_a)
        self.assertEqual(accepted['email'], 'a316-bound-admin@example.invalid')
        self.assertEqual(accepted['role'], 'admin')
        self.assertRegex(accepted['accepted_user_id'], r'^usr_[0-9a-f]{16}$')
        self._assert_no_secret(accepted, admin_invite['invite_token'])
        token, principal = self.auth.authenticate(
            'a316-bound-admin@example.invalid', password)
        self.assertTrue(token)
        self.assertEqual(principal['tenant_id'], self.tenant_a)
        self.assertEqual(principal['email'], 'a316-bound-admin@example.invalid')
        self.assertEqual(principal['role'], 'admin')
        # The token is consumed; a different/new password cannot replay it.
        with self.assertRaises(InvitationAuthError):
            self.store.accept_invitation(
                admin_invite['invite_token'], password='Another-Synthetic-Pass-123',
                auth=self.auth)

        # Same flow binds tenant B member role without caller role/email args.
        member_invite = self._issue(
            self.tenant_b, email='a316-member-b@example.invalid', role='member',
            expires_in_days=1)
        member_password = 'Synthetic-A316-Password-B-7c2d'
        member = self.store.accept_invitation(
            member_invite['invite_token'], password=member_password,
            auth=self.auth)
        self.assertEqual(member['tenant_id'], self.tenant_b)
        self.assertEqual(member['email'], 'a316-member-b@example.invalid')
        self.assertEqual(member['role'], 'member')
        self.assertTrue(member['accepted_user_id'])
        _token_b, principal_b = self.auth.authenticate(
            'a316-member-b@example.invalid', member_password)
        self.assertEqual(principal_b['tenant_id'], self.tenant_b)
        self.assertEqual(principal_b['role'], 'member')
        self.assertNotEqual(principal_b['tenant_id'], principal['tenant_id'])

        # Invalid password shape is rejected before consuming the invitation.
        short_invite = self._issue(
            email='a316-short-pass@example.invalid', role='member',
            expires_in_days=1)
        with self.assertRaises(InvitationValidationError):
            self.store.accept_invitation(
                short_invite['invite_token'], password='short', auth=self.auth)
        self.assertEqual(self.store.verify_invitation(short_invite['invite_token'])
                         ['status'], 'active')
        with self.assertRaises(InvitationValidationError):
            self.store.accept_invitation(
                short_invite['invite_token'], password='short')
        with self.assertRaises(InvitationValidationError):
            self.store.accept_invitation(
                short_invite['invite_token'], auth=self.auth)
        with self.assertRaises(InvitationValidationError):
            self.store.accept_invitation(
                short_invite['invite_token'],
                password='Synthetic-A316-Password-9f3a', auth=object())
        self.assertEqual(self.store.verify_invitation(short_invite['invite_token'])
                         ['status'], 'active')

        # Existing account email is rejected before consuming the invitation.
        existing_email = 'a316-existing@example.invalid'
        self.auth.create_user(
            self.tenant_a, existing_email, 'Synthetic-A316-Existing-123', 'member')
        duplicate_invite = self._issue(
            email=existing_email, role='admin', expires_in_days=1)
        with self.assertRaises(InvitationError) as caught:
            self.store.accept_invitation(
                duplicate_invite['invite_token'],
                password='Synthetic-A316-Password-9f3a', auth=self.auth)
        self.assertEqual(str(caught.exception),
                         'An account with that email already exists')
        self._assert_no_secret(str(caught.exception),
                              duplicate_invite['invite_token'])
        self.assertEqual(
            self.store.get_invitation(
                self.tenant_a, duplicate_invite['invitation']['invite_id'])
            ['status'], 'active')
        self.assertEqual(
            self.store.verify_invitation(duplicate_invite['invite_token'])
            ['role'], 'admin')

        # No actual email sending: module has no mail/network/smtp hooks.
        source = Path(pilot_invitations.__file__).read_text(encoding='utf-8')
        for marker in ('smtplib', 'sendmail', 'urllib', 'requests', 'http.client'):
            self.assertNotIn(marker, source)

    def test_expiry_revoke_idempotence_tenant_isolation_and_disabled_tenant(self):
        expiry = datetime.fromtimestamp(T0 + 3600, timezone.utc)
        expiring = self._issue(
            email='a316-expiring@example.invalid', role='member',
            expires_at=expiry, actor='issuer')
        token = expiring['invite_token']
        invite_id = expiring['invitation']['invite_id']
        self.assertEqual(expiring['invitation']['expires_at'], T0 + 3600.0)
        self.clock[0] = T0 + 3599
        self.assertEqual(self.store.verify_invitation(token)['status'], 'active')
        self.clock[0] = T0 + 3600  # boundary now >= expires_at is expired
        with self.assertRaises(InvitationAuthError) as caught:
            self.store.verify_invitation(token)
        self.assertEqual(str(caught.exception), 'Invalid or expired invitation')
        self._assert_no_secret(str(caught.exception), token)
        with self.assertRaises(InvitationAuthError):
            self.store.accept_invitation(token)
        self.assertEqual(
            self.store.get_invitation(self.tenant_a, invite_id)['status'],
            'expired')
        self.clock[0] = T0 + 3700
        revoked_expired = self.store.revoke_invitation(
            self.tenant_a, invite_id, actor='revoker')
        self.assertEqual(revoked_expired['status'], 'revoked')
        self.assertEqual(revoked_expired['revoked_at'], T0 + 3700)
        self.assertEqual(revoked_expired['revoked_by'], 'revoker')
        self.assertIsNone(revoked_expired['accepted_at'])
        self._assert_no_secret(revoked_expired, token)

        # Active invitation revoke is idempotent and kills verify/accept.
        self.clock[0] = T0 + 100
        active = self._issue(
            email='a316-active@example.invalid', role='admin',
            expires_in_days=1)
        active_token = active['invite_token']
        active_id = active['invitation']['invite_id']
        revoked = self.store.revoke_invitation(
            self.tenant_a, active_id, actor='admin-a')
        self.assertEqual(revoked['status'], 'revoked')
        self.assertEqual(revoked['revoked_at'], T0 + 100)
        self.assertEqual(revoked['revoked_by'], 'admin-a')
        self.clock[0] = T0 + 200
        revoked_again = self.store.revoke_invitation(
            self.tenant_a, active_id, actor='other-admin')
        self.assertEqual(revoked_again['revoked_at'], T0 + 100)
        self.assertEqual(revoked_again['revoked_by'], 'admin-a')
        with self.assertRaises(InvitationAuthError):
            self.store.verify_invitation(active_token)
        with self.assertRaises(InvitationAuthError):
            self.store.accept_invitation(active_token)
        self.assertIsNone(self.store.revoke_invitation(
            self.tenant_a, 'inv_' + '0' * 24))
        self.assertIsNone(self.store.revoke_invitation(self.tenant_a, 'bad'))

        # Cross-tenant management cannot see/mutate tenant A's invitations.
        self.assertIsNone(self.store.get_invitation(self.tenant_b, active_id))
        self.assertIsNone(self.store.revoke_invitation(self.tenant_b, active_id))
        self.assertEqual(self.store.list_invitations(self.tenant_b), [])
        self.assertEqual(self.store.get_invitation(
            self.tenant_a, active_id)['revoked_by'], 'admin-a')
        b_result = self._issue(
            self.tenant_b, email='a316-b@example.invalid', role='member',
            expires_in_days=1)
        b_id = b_result['invitation']['invite_id']
        self.assertEqual([item['invite_id'] for item in
                          self.store.list_invitations(self.tenant_a)],
                         [invite_id, active_id])
        self.assertEqual([item['invite_id'] for item in
                          self.store.list_invitations(self.tenant_b)],
                         [b_id])
        self.assertIsNone(self.store.get_invitation(self.tenant_a, b_id))
        self.assertIsNone(self.store.revoke_invitation(self.tenant_a, b_id))
        verified_b = self.store.verify_invitation(b_result['invite_token'])
        self.assertEqual(verified_b['tenant_id'], self.tenant_b)
        accepted_b = self.store.accept_invitation(b_result['invite_token'])
        self.assertEqual(accepted_b['tenant_id'], self.tenant_b)

        # A296 tenant_access_state disabled tenant cannot verify/accept/issue.
        c_result = self._issue(
            self.tenant_b, email='a316-disabled-b@example.invalid',
            role='member', expires_in_days=1)
        c_token = c_result['invite_token']
        connection = sqlite3.connect(self.auth_path)
        try:
            connection.execute(
                'CREATE TABLE IF NOT EXISTS tenant_access_state ('
                ' tenant_id TEXT PRIMARY KEY,'
                ' status TEXT NOT NULL CHECK(status IN (\'active\',\'disabled\')),'
                ' updated_at REAL NOT NULL, disabled_at REAL)')
            connection.execute(
                'INSERT OR REPLACE INTO tenant_access_state'
                '(tenant_id,status,updated_at,disabled_at) VALUES(?,?,?,?)',
                (self.tenant_b, 'disabled', T0 + 300, T0 + 300))
            connection.commit()
        finally:
            connection.close()
        self.clock[0] = T0 + 310
        with self.assertRaises(InvitationAuthError) as caught:
            self.store.verify_invitation(c_token)
        self.assertEqual(str(caught.exception), 'Invalid or expired invitation')
        with self.assertRaises(InvitationAuthError):
            self.store.accept_invitation(c_token)
        self.assertEqual(
            self.store.get_invitation(
                self.tenant_b, c_result['invitation']['invite_id'])['status'],
            'active')
        with self.assertRaises(InvitationError) as caught:
            self.store.issue_invitation(
                self.tenant_b, email='a316-blocked@example.invalid',
                role='member', expires_in_days=1)
        self.assertEqual(str(caught.exception), 'Tenant is not active')
        connection = sqlite3.connect(self.auth_path)
        try:
            connection.execute(
                'UPDATE tenant_access_state SET status=?, updated_at=? '
                'WHERE tenant_id=?', ('active', T0 + 320, self.tenant_b))
            connection.commit()
        finally:
            connection.close()
        self.clock[0] = T0 + 330
        self.assertEqual(self.store.verify_invitation(c_token)['status'], 'active')
        accepted_c = self.store.accept_invitation(c_token)
        self.assertEqual(accepted_c['tenant_id'], self.tenant_b)
        self.assertEqual(accepted_c['accepted_at'], T0 + 330)

    def test_validation_persistence_reopen_concurrency_and_secret_free_errors(self):
        # Issue validation is secret-free and writes nothing.
        before = self.store.list_invitations(self.tenant_a)
        invalid_issues = [
            dict(tenant_id='', email='x@example.invalid', role='member'),
            dict(tenant_id=None, email='x@example.invalid', role='member'),
            dict(tenant_id='ten_missing', email='x@example.invalid', role='member'),
            dict(tenant_id=self.tenant_a, email='', role='member'),
            dict(tenant_id=self.tenant_a, email=None, role='member'),
            dict(tenant_id=self.tenant_a, email='not-an-email', role='member'),
            dict(tenant_id=self.tenant_a, email='a@b', role='member'),
            dict(tenant_id=self.tenant_a, email='bad\n@example.invalid', role='member'),
            dict(tenant_id=self.tenant_a, email='x' * 250 + '@example.invalid',
                 role='member'),
            dict(tenant_id=self.tenant_a, email='x@example.invalid', role='owner'),
            dict(tenant_id=self.tenant_a, email='x@example.invalid', role=''),
            dict(tenant_id=self.tenant_a, email='x@example.invalid', role=None),
            dict(tenant_id=self.tenant_a, email='x@example.invalid', role='member',
                 expires_in_days=0),
            dict(tenant_id=self.tenant_a, email='x@example.invalid', role='member',
                 expires_in_days=-1),
            dict(tenant_id=self.tenant_a, email='x@example.invalid', role='member',
                 expires_in_days=True),
            dict(tenant_id=self.tenant_a, email='x@example.invalid', role='member',
                 expires_in_days=1.5),
            dict(tenant_id=self.tenant_a, email='x@example.invalid', role='member',
                 expires_in_days=pilot_invitations.MAX_EXPIRY_DAYS + 1),
            dict(tenant_id=self.tenant_a, email='x@example.invalid', role='member',
                 expires_at=datetime.fromtimestamp(T0 - 1, timezone.utc)),
            dict(tenant_id=self.tenant_a, email='x@example.invalid', role='member',
                 expires_at=datetime(2026, 1, 1)),
            dict(tenant_id=self.tenant_a, email='x@example.invalid', role='member',
                 expires_at='2026-01-01T00:00:00'),
            dict(tenant_id=self.tenant_a, email='x@example.invalid', role='member',
                 expires_at='not-a-time'),
            dict(tenant_id=self.tenant_a, email='x@example.invalid', role='member',
                 expires_at=float('nan')),
            dict(tenant_id=self.tenant_a, email='x@example.invalid', role='member',
                 expires_at=T0 + 10, expires_in_days=1),
            dict(tenant_id=self.tenant_a, email='x@example.invalid', role='member',
                 expires_at=T0 + 10, actor='bad\nactor'),
        ]
        for kwargs in invalid_issues:
            tenant_id = kwargs.pop('tenant_id')
            with self.subTest(issue=kwargs):
                with self.assertRaises((InvitationValidationError, InvitationError)):
                    self.store.issue_invitation(tenant_id, **kwargs)
        self.assertEqual(self.store.list_invitations(self.tenant_a), before)
        self.assertEqual(ALLOWED_ROLES, ('admin', 'member'))
        iso_invite = self._issue(
            email='a316-iso@example.invalid', role='member',
            expires_at='2027-01-15T12:00:00Z')
        self.assertEqual(iso_invite['invitation']['expires_at'],
                         datetime(2027, 1, 15, 12, tzinfo=timezone.utc).timestamp())
        no_expiry = self._issue(
            email='a316-no-expiry@example.invalid', role='member')
        self.assertIsNone(no_expiry['invitation']['expires_at'])
        self.clock[0] = T0 + 20 * 365 * 86400
        self.assertEqual(self.store.verify_invitation(no_expiry['invite_token'])
                         ['status'], 'active')
        self.clock[0] = T0

        # Persistence across reopen preserves hashed-only storage and token.
        persisted = self._issue(
            email='a316-persisted@example.invalid', role='admin',
            expires_in_days=1, actor='persist')
        token = persisted['invite_token']
        invite_id = persisted['invitation']['invite_id']
        self.store.close()
        reopened = TenantInvitationStore(self.root, now=lambda: self.clock[0])
        self.addCleanup(reopened.close)
        self.store = reopened
        self.assertEqual(reopened.get_invitation(self.tenant_a, invite_id),
                         persisted['invitation'])
        self._assert_no_secret(reopened.get_invitation(self.tenant_a, invite_id),
                               token)
        self.assertEqual(reopened.verify_invitation(token), persisted['invitation'])
        self.clock[0] = T0 + 50
        accepted = reopened.accept_invitation(token)
        self.assertEqual(accepted['accepted_at'], T0 + 50)
        self.assertEqual(reopened.get_invitation(self.tenant_a, invite_id)
                         ['status'], 'accepted')
        raw = self.auth_path.read_bytes()
        _invite_id, secret = self._token_parts(token)
        self.assertNotIn(token.encode('utf-8'), raw)
        self.assertNotIn(secret.encode('utf-8'), raw)
        self.assertIn(hashlib.sha256(token.encode('utf-8')).hexdigest()
                      .encode('utf-8'), raw)

        # Concurrent acceptance permits exactly one winner (single-use atomic).
        concurrent = self._issue(
            email='a316-concurrent@example.invalid', role='member',
            expires_in_days=1)
        concurrent_token = concurrent['invite_token']
        self.clock[0] = T0 + 60
        def attempt(_index):
            try:
                return ('ok', reopened.accept_invitation(concurrent_token))
            except InvitationError as exc:
                return ('error', type(exc).__name__, str(exc))
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(attempt, range(8)))
        successes = [item for item in outcomes if item[0] == 'ok']
        failures = [item for item in outcomes if item[0] == 'error']
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(failures), 7)
        self.assertTrue(all(item[1] == 'InvitationAuthError' for item in failures))
        self.assertTrue(all(item[2] == 'Invalid or expired invitation'
                            for item in failures))
        for item in failures:
            self._assert_no_secret(item[2], concurrent_token)
        self.assertEqual(
            reopened.get_invitation(
                self.tenant_a, concurrent['invitation']['invite_id'])
            ['status'], 'accepted')

        # Closed store and invalid clock fail safely with secret-free errors.
        reopened.close()
        for operation in (
                lambda: reopened.get_invitation(self.tenant_a, invite_id),
                lambda: reopened.list_invitations(self.tenant_a),
                lambda: reopened.revoke_invitation(self.tenant_a, invite_id),
                lambda: reopened.verify_invitation(token),
                lambda: reopened.accept_invitation(token)):
            with self.assertRaises(InvitationStorageError):
                operation()
        with self.assertRaises(ValueError):
            TenantInvitationStore(self.root, now='not-callable')
        bad_clock = TenantInvitationStore(self.root, now=lambda: float('nan'))
        self.addCleanup(bad_clock.close)
        with self.assertRaises(InvitationError) as caught:
            bad_clock.list_invitations(self.tenant_a)
        self.assertEqual(str(caught.exception), 'Invitation clock is invalid')
        self._assert_no_secret(str(caught.exception), token)


if __name__ == '__main__':
    unittest.main()

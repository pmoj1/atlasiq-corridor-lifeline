"""Synthetic tests for tenant-scoped pilot API-key management backend (A311).

Temp SQLite ``auth.sqlite3`` files and injected deterministic clocks only; no
real credentials, network, provider or deployment calls. Proves:
- issue returns a high-entropy one-time credential; only a SHA-256 hash is
  stored (no plaintext in storage/schema/raw DB), and all later get/list/
  verify/revoke/rotate metadata never contains the secret or hash;
- explicit allow-listed scopes, required-scope enforcement and generic
  unknown/wrong/revoked/expired credential rejection;
- expiry boundaries, rotation invalidating the old secret and returning the
  replacement secret once, idempotent revocation, revoked-key rotate refusal;
- tenant isolation for issue/get/list/rotate/revoke/verify and A296
  tenant_access_state disabled-tenant enforcement;
- last-used timestamp/use-count updates only on successful verification,
  including concurrent verification, plus persistence across reopen, private
  file permissions, invalid-input validation and secret-free error messages.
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

from corridor_lifeline import pilot_api_keys
from corridor_lifeline.pilot_api_keys import (
    ALLOWED_SCOPES,
    APIKeyAuthError,
    APIKeyError,
    APIKeyNotFoundError,
    APIKeyPermissionError,
    APIKeyStateError,
    APIKeyStorageError,
    APIKeyValidationError,
    TenantAPIKeyStore,
)
from corridor_lifeline.tenant_auth import TenantAuthStore

T0 = 1_800_000_000.0
CREDENTIAL_RE = re.compile(
    r'^atlk_key_[0-9a-f]{24}\.[A-Za-z0-9_-]{43}$')


class PilotAPIKeyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.auth_path = self.root / 'auth.sqlite3'
        self.auth = TenantAuthStore(self.auth_path, iterations=1000)
        self.addCleanup(self.auth.close)
        self.tenant_a = self.auth.create_tenant('A311 Synthetic Alpha')
        self.tenant_b = self.auth.create_tenant('A311 Synthetic Bravo')
        self.clock = [T0]
        self.store = TenantAPIKeyStore(self.root, now=lambda: self.clock[0])
        self.addCleanup(self.store.close)

    def _issue(self, tenant_id=None, *, name='synthetic-key',
               scopes=('read:readings',), **kwargs):
        return self.store.issue_key(
            tenant_id or self.tenant_a, name=name, scopes=scopes, **kwargs)

    def _credential_parts(self, credential):
        prefix = pilot_api_keys.API_KEY_PREFIX
        rest = credential[len(prefix):]
        key_id, secret = rest.split('.', 1)
        return key_id, secret

    def _assert_no_secret(self, value, credential):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        _key_id, secret = self._credential_parts(credential)
        self.assertNotIn(credential, text)
        self.assertNotIn(secret, text)
        self.assertNotIn('secret_hash', text)
        self.assertNotIn('api_key', text)

    def test_issue_verify_scopes_secret_hashed_once_and_tenant_isolation(self):
        result = self._issue(
            name='CI synthetic key',
            scopes=['write:readings', 'read:readings', 'read:readings'],
            expires_in_days=1, actor='a311-admin@example.invalid')
        self.assertEqual(set(result), {'api_key', 'key'})
        credential = result['api_key']
        public = result['key']
        self.assertRegex(credential, CREDENTIAL_RE)
        key_id, secret = self._credential_parts(credential)
        self.assertEqual(public['key_id'], key_id)
        self.assertEqual(public['tenant_id'], self.tenant_a)
        self.assertEqual(public['name'], 'CI synthetic key')
        self.assertEqual(public['scopes'], ['read:readings', 'write:readings'])
        self.assertEqual(public['created_at'], T0)
        self.assertEqual(public['created_by'], 'a311-admin@example.invalid')
        self.assertEqual(public['expires_at'], T0 + 86400.0)
        self.assertIsNone(public['rotated_at'])
        self.assertIsNone(public['rotated_by'])
        self.assertIsNone(public['revoked_at'])
        self.assertIsNone(public['revoked_by'])
        self.assertIsNone(public['last_used_at'])
        self.assertEqual(public['use_count'], 0)
        self.assertEqual(public['status'], 'active')
        self._assert_no_secret(public, credential)

        # Storage has only a SHA-256 hash; no plaintext column/value/raw bytes.
        connection = sqlite3.connect(self.auth_path)
        connection.row_factory = sqlite3.Row
        try:
            columns = [row['name'] for row in connection.execute(
                'PRAGMA table_info(tenant_api_keys)').fetchall()]
            self.assertIn('secret_hash', columns)
            self.assertNotIn('api_key', columns)
            self.assertNotIn('secret', columns)
            row = connection.execute(
                'SELECT * FROM tenant_api_keys WHERE key_id=?', (key_id,)).fetchone()
            self.assertIsNotNone(row)
            row_dict = dict(row)
        finally:
            connection.close()
        expected_hash = hashlib.sha256(credential.encode('utf-8')).hexdigest()
        self.assertEqual(row_dict['secret_hash'], expected_hash)
        self.assertRegex(row_dict['secret_hash'], r'^[0-9a-f]{64}$')
        self.assertNotEqual(row_dict['secret_hash'], credential)
        self.assertNotEqual(row_dict['secret_hash'], secret)
        row_text = json.dumps(row_dict, sort_keys=True, default=str)
        self.assertNotIn(credential, row_text)
        self.assertNotIn(secret, row_text)
        raw_db = self.auth_path.read_bytes()
        self.assertNotIn(credential.encode('utf-8'), raw_db)
        self.assertNotIn(secret.encode('utf-8'), raw_db)
        self.assertEqual(stat.S_IMODE(os.stat(self.auth_path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode), 0o700)

        # get/list are own-tenant, public-only and never return the secret.
        fetched = self.store.get_key(self.tenant_a, key_id)
        self.assertEqual(fetched, public)
        self._assert_no_secret(fetched, credential)
        self.assertEqual(self.store.list_keys(self.tenant_a), [public])
        self.assertEqual(self.store.list_keys(self.tenant_b), [])
        self.assertIsNone(self.store.get_key(self.tenant_b, key_id))
        self.assertIsNone(self.store.get_key(self.tenant_a, 'not-a-key-id'))

        # Successful verify updates last_used_at/use_count; required scope checked.
        self.clock[0] = T0 + 10
        verified = self.store.verify_key(
            credential, required_scope='read:readings')
        self.assertEqual(verified['tenant_id'], self.tenant_a)
        self.assertEqual(verified['key_id'], key_id)
        self.assertEqual(verified['scopes'], ['read:readings', 'write:readings'])
        self.assertEqual(verified['last_used_at'], T0 + 10)
        self.assertEqual(verified['use_count'], 1)
        self.assertEqual(verified['status'], 'active')
        self._assert_no_secret(verified, credential)
        self.clock[0] = T0 + 20
        verified = self.store.verify_key(
            credential, required_scope='write:readings')
        self.assertEqual(verified['last_used_at'], T0 + 20)
        self.assertEqual(verified['use_count'], 2)
        self.assertEqual(self.store.get_key(self.tenant_a, key_id)['use_count'], 2)

        # Missing scope raises permission error and does not update last-used.
        with self.assertRaises(APIKeyPermissionError) as caught:
            self.store.verify_key(credential, required_scope='read:audit')
        self.assertEqual(str(caught.exception),
                         'API key does not have the required scope')
        self._assert_no_secret(str(caught.exception), credential)
        unchanged = self.store.get_key(self.tenant_a, key_id)
        self.assertEqual(unchanged['use_count'], 2)
        self.assertEqual(unchanged['last_used_at'], T0 + 20)

        # Wrong/unknown/malformed credentials are generic and never update state.
        bad_values = [
            None, '', 'not-a-key', credential + 'x',
            credential[:-1] + ('A' if credential[-1] != 'A' else 'B'),
            credential.replace(key_id, 'key_' + '0' * 24),
            credential.replace(secret, secret[:-1] + (
                'A' if secret[-1] != 'A' else 'B')),
            'atlk_key_' + 'a' * 24 + '.' + 'b' * 43,
        ]
        for bad in bad_values:
            with self.subTest(bad=bad):
                with self.assertRaises(APIKeyAuthError) as caught:
                    self.store.verify_key(bad)
                self.assertEqual(str(caught.exception), 'Invalid API key')
                if isinstance(bad, str) and credential:
                    self.assertNotIn(credential, str(caught.exception))
                    self.assertNotIn(secret, str(caught.exception))
        self.assertEqual(
            self.store.get_key(self.tenant_a, key_id)['use_count'], 2)

        # Cross-tenant management calls cannot see/modify tenant A's key.
        self.assertIsNone(self.store.revoke_key(
            self.tenant_b, key_id, actor='other@example.invalid'))
        for target in (key_id, 'key_' + '0' * 24, 'bad', None):
            with self.assertRaises(APIKeyNotFoundError) as caught:
                self.store.rotate_key(self.tenant_b, target)
            self.assertEqual(str(caught.exception), 'API key not found')
            self._assert_no_secret(str(caught.exception), credential)
        self.assertEqual(self.store.list_keys(self.tenant_b), [])
        self.assertEqual(self.store.get_key(self.tenant_a, key_id)['use_count'], 2)

        result_b = self._issue(
            self.tenant_b, name='Bravo key', scopes=['read:feedback'])
        self.assertEqual(result_b['key']['tenant_id'], self.tenant_b)
        verified_b = self.store.verify_key(result_b['api_key'])
        self.assertEqual(verified_b['tenant_id'], self.tenant_b)
        self.assertEqual(verified_b['scopes'], ['read:feedback'])
        self.assertEqual([item['key_id'] for item in self.store.list_keys(
            self.tenant_a)], [key_id])
        self.assertEqual([item['key_id'] for item in self.store.list_keys(
            self.tenant_b)], [result_b['key']['key_id']])

    def test_expiry_rotation_revocation_idempotence_and_validation(self):
        self.clock[0] = T0
        expiry = datetime.fromtimestamp(T0 + 3600, timezone.utc)
        first = self._issue(
            name='expiring key', scopes=['read:readings', 'manage:keys'],
            expires_at=expiry, actor='issuer@example.invalid')
        credential = first['api_key']
        key_id = first['key']['key_id']
        self.assertEqual(first['key']['expires_at'], T0 + 3600.0)
        self.assertIsNone(first['key']['rotated_at'])

        self.clock[0] = T0 + 3599
        ok = self.store.verify_key(credential)
        self.assertEqual(ok['last_used_at'], T0 + 3599)
        self.assertEqual(ok['use_count'], 1)
        self.clock[0] = T0 + 3600  # expiry boundary is now >= expires_at
        with self.assertRaises(APIKeyAuthError) as caught:
            self.store.verify_key(credential)
        self.assertEqual(str(caught.exception), 'Invalid API key')
        self._assert_no_secret(str(caught.exception), credential)
        self.assertEqual(self.store.get_key(self.tenant_a, key_id)['status'],
                         'expired')
        self.assertEqual(self.store.get_key(self.tenant_a, key_id)['use_count'], 1)
        self.assertEqual(self.store.get_key(self.tenant_a, key_id)['last_used_at'],
                         T0 + 3599)

        # Rotate an expired key: new secret returned once, old secret dies,
        # scopes/expiry update, last-used resets.
        self.clock[0] = T0 + 4000
        rotated = self.store.rotate_key(
            self.tenant_a, key_id, scopes=['read:audit'],
            expires_in_days=2, actor='rotator@example.invalid')
        self.assertEqual(set(rotated), {'api_key', 'key'})
        new_credential = rotated['api_key']
        self.assertNotEqual(new_credential, credential)
        self.assertRegex(new_credential, CREDENTIAL_RE)
        self.assertEqual(self._credential_parts(new_credential)[0], key_id)
        self._assert_no_secret(rotated['key'], new_credential)
        self.assertEqual(rotated['key']['key_id'], key_id)
        self.assertEqual(rotated['key']['scopes'], ['read:audit'])
        self.assertEqual(rotated['key']['created_at'], T0)
        self.assertEqual(rotated['key']['created_by'], 'issuer@example.invalid')
        self.assertEqual(rotated['key']['rotated_at'], T0 + 4000)
        self.assertEqual(rotated['key']['rotated_by'], 'rotator@example.invalid')
        self.assertEqual(rotated['key']['expires_at'], T0 + 4000 + 2 * 86400.0)
        self.assertIsNone(rotated['key']['last_used_at'])
        self.assertEqual(rotated['key']['use_count'], 0)
        self.assertEqual(rotated['key']['status'], 'active')
        with self.assertRaises(APIKeyAuthError):
            self.store.verify_key(credential)
        verified = self.store.verify_key(new_credential, required_scope='read:audit')
        self.assertEqual(verified['tenant_id'], self.tenant_a)
        self.assertEqual(verified['use_count'], 1)
        self._assert_no_secret(self.store.get_key(self.tenant_a, key_id),
                               new_credential)

        # Rotate with omitted scopes/expiry preserves current policy.
        self.clock[0] = T0 + 4010
        rotated_again = self.store.rotate_key(
            self.tenant_a, key_id, actor='rotator2@example.invalid')
        self.assertEqual(rotated_again['key']['scopes'], ['read:audit'])
        self.assertEqual(rotated_again['key']['expires_at'], T0 + 4000 + 2 * 86400.0)
        self.assertEqual(rotated_again['key']['rotated_at'], T0 + 4010)
        self.assertEqual(rotated_again['key']['rotated_by'],
                         'rotator2@example.invalid')
        self.assertNotEqual(rotated_again['api_key'], new_credential)
        self.assertIsNone(rotated_again['key']['last_used_at'])
        self.assertEqual(rotated_again['key']['use_count'], 0)
        with self.assertRaises(APIKeyAuthError):
            self.store.verify_key(new_credential)
        latest_credential = rotated_again['api_key']
        self.assertEqual(self.store.verify_key(latest_credential)['use_count'], 1)

        # Revoke is terminal, idempotent and returns public metadata only.
        self.clock[0] = T0 + 4020
        revoked = self.store.revoke_key(
            self.tenant_a, key_id, actor='revoker@example.invalid')
        self.assertEqual(revoked['status'], 'revoked')
        self.assertEqual(revoked['revoked_at'], T0 + 4020)
        self.assertEqual(revoked['revoked_by'], 'revoker@example.invalid')
        self._assert_no_secret(revoked, latest_credential)
        with self.assertRaises(APIKeyAuthError):
            self.store.verify_key(latest_credential)
        with self.assertRaises(APIKeyStateError) as caught:
            self.store.rotate_key(self.tenant_a, key_id)
        self.assertEqual(str(caught.exception),
                         'Revoked API key cannot be rotated')
        self.assertEqual(self.store.get_key(self.tenant_a, key_id)['use_count'], 1)
        self.clock[0] = T0 + 5000
        revoked_again = self.store.revoke_key(
            self.tenant_a, key_id, actor='another@example.invalid')
        self.assertEqual(revoked_again['revoked_at'], T0 + 4020)
        self.assertEqual(revoked_again['revoked_by'], 'revoker@example.invalid')
        self.assertEqual(self.store.get_key(self.tenant_a, key_id)['status'],
                         'revoked')
        self._assert_no_secret(self.store.list_keys(self.tenant_a), latest_credential)

        # Non-expiring key remains valid far in the future; explicit scopes required.
        self.clock[0] = T0
        permanent = self._issue(
            name='no expiry', scopes=['read:documents', 'write:documents'])
        self.assertIsNone(permanent['key']['expires_at'])
        self.clock[0] = T0 + 20 * 365 * 86400
        self.assertEqual(self.store.verify_key(permanent['api_key'])['status'],
                         'active')

        # Validation is secret-free and rejects unsafe input before writes.
        self.clock[0] = T0
        before_count = len(self.store.list_keys(self.tenant_a))
        invalid_issues = [
            dict(tenant_id='', name='x', scopes=['read:readings']),
            dict(tenant_id=None, name='x', scopes=['read:readings']),
            dict(tenant_id='ten_missing', name='x', scopes=['read:readings']),
            dict(tenant_id=self.tenant_a, name='', scopes=['read:readings']),
            dict(tenant_id=self.tenant_a, name='x' * 101, scopes=['read:readings']),
            dict(tenant_id=self.tenant_a, name='bad\nname', scopes=['read:readings']),
            dict(tenant_id=self.tenant_a, name='x', scopes=[]),
            dict(tenant_id=self.tenant_a, name='x', scopes='read:readings'),
            dict(tenant_id=self.tenant_a, name='x', scopes=['unknown']),
            dict(tenant_id=self.tenant_a, name='x', scopes=[1]),
            dict(tenant_id=self.tenant_a, name='x',
                 scopes=['read:readings'] * (pilot_api_keys.MAX_SCOPES_PER_KEY + 1)),
            dict(tenant_id=self.tenant_a, name='x', scopes=['read:readings'],
                 expires_in_days=0),
            dict(tenant_id=self.tenant_a, name='x', scopes=['read:readings'],
                 expires_in_days=-1),
            dict(tenant_id=self.tenant_a, name='x', scopes=['read:readings'],
                 expires_in_days=True),
            dict(tenant_id=self.tenant_a, name='x', scopes=['read:readings'],
                 expires_in_days=1.5),
            dict(tenant_id=self.tenant_a, name='x', scopes=['read:readings'],
                 expires_in_days=pilot_api_keys.MAX_EXPIRY_DAYS + 1),
            dict(tenant_id=self.tenant_a, name='x', scopes=['read:readings'],
                 expires_at=datetime.fromtimestamp(T0 - 1, timezone.utc)),
            dict(tenant_id=self.tenant_a, name='x', scopes=['read:readings'],
                 expires_at=datetime(2026, 1, 1)),
            dict(tenant_id=self.tenant_a, name='x', scopes=['read:readings'],
                 expires_at='2026-01-01T00:00:00'),
            dict(tenant_id=self.tenant_a, name='x', scopes=['read:readings'],
                 expires_at='not-a-time'),
            dict(tenant_id=self.tenant_a, name='x', scopes=['read:readings'],
                 expires_at=float('nan')),
            dict(tenant_id=self.tenant_a, name='x', scopes=['read:readings'],
                 expires_at=T0 + 10, expires_in_days=1),
            dict(tenant_id=self.tenant_a, name='x', scopes=['read:readings'],
                 expires_at=T0 + 10, actor='bad\nactor'),
        ]
        for kwargs in invalid_issues:
            tenant_id = kwargs.pop('tenant_id')
            with self.subTest(issue=kwargs):
                with self.assertRaises((APIKeyValidationError, APIKeyError)):
                    self.store.issue_key(tenant_id, **kwargs)
        self.assertEqual(len(self.store.list_keys(self.tenant_a)), before_count)
        # ISO aware expires_at is accepted.
        iso_key = self._issue(
            name='iso expiry', scopes=['read:readings'],
            expires_at='2027-01-15T12:00:00Z')
        self.assertEqual(iso_key['key']['expires_at'],
                         datetime(2027, 1, 15, 12, tzinfo=timezone.utc).timestamp())

        with self.assertRaises(APIKeyValidationError):
            self.store.issue_key(self.tenant_a, name='x', scopes=['read:readings'],
                                 expires_in_days=True)
        with self.assertRaises(APIKeyValidationError):
            self.store.rotate_key(self.tenant_a, key_id, expires_at=T0,
                                  expires_in_days=1)
        with self.assertRaises(APIKeyValidationError):
            self.store.rotate_key(self.tenant_a, key_id, expires_at=None)
        with self.assertRaises(APIKeyValidationError):
            self.store.rotate_key(self.tenant_a, key_id, scopes=[])
        with self.assertRaises(APIKeyValidationError):
            self.store.verify_key(permanent['api_key'], required_scope='bogus')

    def test_persistence_reopen_disabled_tenant_and_lifecycle_isolation(self):
        first = self._issue(
            name='persisted alpha', scopes=['read:readings'], actor='admin-a')
        credential = first['api_key']
        key_id = first['key']['key_id']
        result_b = self._issue(
            self.tenant_b, name='bravo key', scopes=['read:feedback'])
        self.store.close()
        reopened = TenantAPIKeyStore(self.root, now=lambda: self.clock[0])
        self.addCleanup(reopened.close)
        self.store = reopened
        self.assertEqual(reopened.get_key(self.tenant_a, key_id), first['key'])
        self._assert_no_secret(reopened.get_key(self.tenant_a, key_id), credential)
        self.clock[0] = T0 + 50
        verified = reopened.verify_key(credential)
        self.assertEqual(verified['tenant_id'], self.tenant_a)
        self.assertEqual(verified['last_used_at'], T0 + 50)
        self.assertEqual(verified['use_count'], 1)
        self.assertEqual(reopened.verify_key(result_b['api_key'])['tenant_id'],
                         self.tenant_b)

        # A296 tenant_access_state disabled tenant rejects verification and issue.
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
                (self.tenant_b, 'disabled', T0 + 60, T0 + 60))
            connection.commit()
        finally:
            connection.close()
        self.clock[0] = T0 + 70
        with self.assertRaises(APIKeyAuthError) as caught:
            reopened.verify_key(result_b['api_key'])
        self.assertEqual(str(caught.exception), 'Invalid API key')
        self._assert_no_secret(str(caught.exception), result_b['api_key'])
        self.assertEqual(reopened.get_key(
            self.tenant_b, result_b['key']['key_id'])['use_count'], 1)
        with self.assertRaises(APIKeyError) as caught:
            reopened.issue_key(self.tenant_b, name='blocked', scopes=['read:audit'])
        self.assertEqual(str(caught.exception), 'Tenant is not active')
        # Tenant A remains active and verifies independently.
        self.assertEqual(reopened.verify_key(credential)['tenant_id'],
                         self.tenant_a)
        connection = sqlite3.connect(self.auth_path)
        try:
            connection.execute(
                'UPDATE tenant_access_state SET status=?, updated_at=? '
                'WHERE tenant_id=?', ('active', T0 + 80, self.tenant_b))
            connection.commit()
        finally:
            connection.close()
        self.clock[0] = T0 + 90
        self.assertEqual(reopened.verify_key(result_b['api_key'])['tenant_id'],
                         self.tenant_b)
        self.assertEqual(reopened.get_key(
            self.tenant_a, key_id)['use_count'], 2)

        # Closed store and invalid clock fail safely without leaking data.
        reopened.close()
        for operation in (
                lambda: reopened.get_key(self.tenant_a, key_id),
                lambda: reopened.list_keys(self.tenant_a),
                lambda: reopened.revoke_key(self.tenant_a, key_id),
                lambda: reopened.verify_key(credential)):
            with self.assertRaises(APIKeyStorageError):
                operation()
        with self.assertRaises(ValueError):
            TenantAPIKeyStore(self.root, now='not-callable')
        bad_clock_store = TenantAPIKeyStore(self.root, now=lambda: float('nan'))
        self.addCleanup(bad_clock_store.close)
        with self.assertRaises(APIKeyError) as caught:
            bad_clock_store.list_keys(self.tenant_a)
        self.assertEqual(str(caught.exception), 'API key clock is invalid')

    def test_concurrent_last_used_tracking_and_secret_free_errors(self):
        result = self._issue(
            name='concurrent key', scopes=['read:readings'], actor='admin')
        credential = result['api_key']
        key_id = result['key']['key_id']
        self.clock[0] = T0 + 100
        workers, each = 8, 5
        def verify_many(_index):
            records = []
            for _ in range(each):
                record = self.store.verify_key(credential, required_scope='read:readings')
                records.append(record)
            return records
        with ThreadPoolExecutor(max_workers=workers) as pool:
            outcomes = list(pool.map(verify_many, range(workers)))
        records = [item for group in outcomes for item in group]
        self.assertEqual(len(records), workers * each)
        self.assertTrue(all(record['tenant_id'] == self.tenant_a for record in records))
        self.assertTrue(all('api_key' not in record and 'secret_hash' not in record
                            for record in records))
        final = self.store.get_key(self.tenant_a, key_id)
        self.assertEqual(final['use_count'], workers * each)
        self.assertEqual(final['last_used_at'], T0 + 100)
        self._assert_no_secret(final, credential)
        # Concurrent wrong-scope/invalid calls do not increment counters.
        def bad_verify(index):
            if index % 2:
                with self.assertRaises(APIKeyPermissionError):
                    self.store.verify_key(credential, required_scope='read:audit')
            else:
                with self.assertRaises(APIKeyAuthError):
                    self.store.verify_key(
                        credential[:-1] + ('A' if credential[-1] != 'A' else 'B'))
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(bad_verify, range(20)))
        self.assertEqual(self.store.get_key(self.tenant_a, key_id)['use_count'],
                         workers * each)

        # All error paths are fixed/secret-free.
        errors = []
        for operation in (
                lambda: self.store.verify_key(credential, required_scope='write:feedback'),
                lambda: self.store.verify_key('bad'),
                lambda: self.store.rotate_key(self.tenant_b, key_id),
                lambda: self.store.rotate_key(self.tenant_a, 'bad-key'),
                lambda: self.store.issue_key('ten_missing', name='x',
                                             scopes=['read:readings'])):
            try:
                operation()
            except APIKeyError as exc:
                errors.append(str(exc))
            else:
                self.fail('expected APIKeyError')
        for message in errors:
            self._assert_no_secret(message, credential)
            self.assertNotIn('\n', message)
        self.assertFalse(any('Traceback' in message for message in errors))
        self.assertIn('Invalid API key', errors)
        self.assertIn('API key not found', errors)
        # Public records never expose secret/hash or unexpected fields.
        expected_fields = {
            'key_id', 'tenant_id', 'name', 'scopes', 'created_at', 'created_by',
            'expires_at', 'rotated_at', 'rotated_by', 'revoked_at', 'revoked_by',
            'last_used_at', 'use_count', 'status',
        }
        self.assertEqual(set(self.store.get_key(self.tenant_a, key_id)),
                         expected_fields)
        self.assertEqual(set(self.store.list_keys(self.tenant_a)[0]),
                         expected_fields)
        # Plaintext credential/secret values are absent from auth.sqlite3 bytes;
        # the stored SHA-256 hash is the only persisted credential material.
        raw = self.auth_path.read_bytes()
        _key_id, secret = self._credential_parts(credential)
        self.assertNotIn(secret.encode('utf-8'), raw)
        self.assertNotIn(credential.encode('utf-8'), raw)
        self.assertIn(
            hashlib.sha256(credential.encode('utf-8')).hexdigest().encode('utf-8'),
            raw)


if __name__ == '__main__':
    unittest.main()

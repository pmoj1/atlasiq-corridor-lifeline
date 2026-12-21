"""A296 founder-run pilot tenant provisioning backend tests.

Synthetic temp SQLite/data directories only. No real credentials in fixtures:
all one-time credentials are generated at runtime by the module under test.
Covers one-time credential return/hash-at-rest/no-log, duplicate tenant/user
rejection, explicit re-run refusal, disabled tenant authentication denial
(including existing session and tenant-scope denial), dry-run zero-write
behavior, persistence, audit-chain integrity, module CLI output safety and
validation without side effects.
"""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from corridor_lifeline import pilot_tenant_provisioning as provision
from corridor_lifeline.pilot_tenant_provisioning import (
    ProvisioningError, TenantProvisioner, disable_tenant, enable_tenant,
    generate_one_time_credential, provision_tenant,
)
from corridor_lifeline.tenant_auth import AuthError, TenantAuthStore

EMAIL_A = 'synthetic.provision.admin@example.invalid'
EMAIL_B = 'synthetic.member.admin@example.invalid'
TENANT_NAME = 'Synthetic Provisioning Operator A'
CREDENTIAL_MARKER = 'SYNTHETIC_NOT_REAL_CREDENTIAL_91'


def files_snapshot(directory):
    root = Path(directory)
    if not root.exists():
        return None
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob('*')) if path.is_file()
    }


class ProvisioningValidationTests(unittest.TestCase):
    def test_generated_credentials_are_random_and_suitable(self):
        first = generate_one_time_credential()
        second = generate_one_time_credential()
        self.assertNotEqual(first, second)
        for value in (first, second):
            self.assertIsInstance(value, str)
            self.assertTrue(value.startswith(provision.CREDENTIAL_PREFIX))
            self.assertGreaterEqual(len(value), 32)
            self.assertLessEqual(len(value), 4096)
            self.assertTrue(value.isprintable())
            self.assertNotIn(' ', value)

    def test_invalid_inputs_rejected_without_creating_or_writing_anything(self):
        invalid_names = [None, '', '   ', 123, ['tenant'], 'x' * 161,
                         'Synthetic\nOperator', 'Synthetic\x00Operator',
                         'Synthetic\x7fOperator']
        invalid_emails = [None, '', 'not-an-email', 'a@b', 123,
                          'line\nbreak@example.invalid',
                          'tab\tin@example.invalid',
                          'x' * 250 + '@example.invalid']
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data_dir = root / 'never-created'
            with TenantProvisioner(data_dir, auth_iterations=1000) as provisioner:
                for dry_run in (False, True):
                    for name in invalid_names:
                        with self.subTest(dry_run=dry_run, name=name):
                            with self.assertRaises(ProvisioningError):
                                provisioner.provision(
                                    name, EMAIL_A, dry_run=dry_run)
                            self.assertFalse(data_dir.exists())
                            self.assertEqual(list(root.iterdir()), [])
                    for email in invalid_emails:
                        with self.subTest(dry_run=dry_run, email=email):
                            with self.assertRaises(ProvisioningError):
                                provisioner.provision(
                                    'Synthetic Valid Name', email,
                                    dry_run=dry_run)
                            self.assertFalse(data_dir.exists())
                            self.assertEqual(list(root.iterdir()), [])
                self.assertIsNone(provisioner.tenant_status(None))
                self.assertIsNone(provisioner.tenant_status(''))
                self.assertIsNone(provisioner.tenant_status('ten_missing'))

    def test_inputs_are_normalized_before_validation_and_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory) / 'data'
            result = provision_tenant(
                data_dir, '  Synthetic   Provisioning Name  ',
                '  Synthetic.Admin@Example.INVALID  ', auth_iterations=1000)
            self.assertEqual(result['tenant_name'],
                             'Synthetic   Provisioning Name')
            self.assertEqual(result['admin_email'],
                             'synthetic.admin@example.invalid')
            self.assertEqual(result['role'], 'admin')


class ProvisioningFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name) / 'private-auth'
        self.provisioner = TenantProvisioner(self.data_dir, auth_iterations=1000)
        self.addCleanup(self.provisioner.close)

    def test_provision_creates_tenant_admin_and_returns_credential_once(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            result = self.provisioner.provision(
                '  ' + TENANT_NAME + '  ', '  ' + EMAIL_A.upper() + '  ')
        self.assertEqual(out.getvalue(), '')
        self.assertEqual(err.getvalue(), '')
        self.assertEqual(result['status'], 'provisioned')
        self.assertFalse(result['dry_run'])
        self.assertFalse(result['would_create'])
        self.assertTrue(result['tenant_id'].startswith('ten_'))
        self.assertTrue(result['user_id'].startswith('usr_'))
        self.assertEqual(result['tenant_name'], TENANT_NAME)
        self.assertEqual(result['admin_email'], EMAIL_A)
        self.assertEqual(result['role'], 'admin')
        self.assertTrue(result['credential_issued_once'])
        credential = result['one_time_credential']
        self.assertIsInstance(credential, str)
        self.assertTrue(credential.startswith(provision.CREDENTIAL_PREFIX))
        self.assertGreaterEqual(len(credential), 32)
        # Provisioning creates only the existing auth database, no extra DBs.
        self.assertEqual(sorted(path.name for path in self.data_dir.iterdir()),
                         ['auth.sqlite3'])
        self.assertEqual(self.provisioner.tenant_status(result['tenant_id']),
                         'active')

        # Verify persisted rows and hash-at-rest through a fresh auth store.
        self.provisioner.close()
        store = TenantAuthStore(str(self.data_dir / 'auth.sqlite3'),
                                iterations=1000)
        try:
            with sqlite3.connect(str(self.data_dir / 'auth.sqlite3')) as db:
                db.row_factory = sqlite3.Row
                tenant_row = db.execute(
                    'SELECT id, name FROM tenants WHERE id=?',
                    (result['tenant_id'],)).fetchone()
                user_row = db.execute(
                    'SELECT id, tenant_id, email, role, password_hash'
                    ' FROM users WHERE id=?', (result['user_id'],)).fetchone()
                self.assertEqual(dict(tenant_row),
                                 {'id': result['tenant_id'], 'name': TENANT_NAME})
                self.assertEqual(user_row['tenant_id'], result['tenant_id'])
                self.assertEqual(user_row['email'], EMAIL_A)
                self.assertEqual(user_row['role'], 'admin')
                self.assertTrue(user_row['password_hash'].startswith(
                    'pbkdf2_sha256$'))
                self.assertNotEqual(user_row['password_hash'], credential)
                self.assertNotIn(credential, user_row['password_hash'])
                self.assertNotIn('password', ''.join(
                    row[1] for row in db.execute(
                        'PRAGMA table_info(tenant_provisioning)')))
                provisioning_row = db.execute(
                    'SELECT * FROM tenant_provisioning WHERE tenant_id=?',
                    (result['tenant_id'],)).fetchone()
                self.assertEqual(provisioning_row['name_key'],
                                 TENANT_NAME.casefold())
                self.assertEqual(provisioning_row['admin_email'], EMAIL_A)
                self.assertEqual(provisioning_row['admin_user_id'],
                                 result['user_id'])
                state_row = db.execute(
                    'SELECT status, disabled_at FROM tenant_access_state'
                    ' WHERE tenant_id=?', (result['tenant_id'],)).fetchone()
                self.assertEqual((state_row['status'], state_row['disabled_at']),
                                 ('active', None))
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM tenant_auto_disabled_users').fetchone()[0],
                    0)
            token, principal = store.authenticate(EMAIL_A, credential)
            self.assertEqual(principal, {
                'user_id': result['user_id'], 'tenant_id': result['tenant_id'],
                'email': EMAIL_A, 'role': 'admin'})
            self.assertEqual(store.resolve_session(token)['user_id'],
                             result['user_id'])
            self.assertEqual(store.require_tenant(principal, result['tenant_id']),
                             principal)
            self.assertIn('tenant_created',
                          [row['event'] for row in
                           store.audit_for_tenant(result['tenant_id'])])
            self.assertIn('user_created',
                          [row['event'] for row in
                           store.audit_for_tenant(result['tenant_id'])])
            audit_text = json.dumps(store.audit_for_tenant(result['tenant_id']))
            for forbidden in (credential, 'password_hash', 'pbkdf2', 'sha256'):
                self.assertNotIn(forbidden, audit_text)
            self.assertTrue(store.verify_audit_chain()['ok'])
        finally:
            store.close()
        # Plaintext credential is absent from the at-rest database bytes and
        # no table/column stores credential material.
        raw_db = (self.data_dir / 'auth.sqlite3').read_bytes()
        self.assertNotIn(credential.encode('utf-8'), raw_db)
        with sqlite3.connect(str(self.data_dir / 'auth.sqlite3')) as db:
            columns = []
            for table in ('tenant_provisioning', 'tenant_access_state',
                          'tenant_auto_disabled_users'):
                columns.extend(row[1] for row in db.execute(
                    f'PRAGMA table_info({table})'))
            self.assertNotIn('credential', columns)
            self.assertNotIn('password', columns)
            self.assertNotIn('token', columns)

    def test_provision_dry_run_fresh_writes_nothing_and_returns_no_credential(self):
        fresh_dir = Path(self.tmp.name) / 'dry-run-never-created'
        with TenantProvisioner(fresh_dir, auth_iterations=1000) as provisioner:
            result = provisioner.provision(
                'Synthetic Dry Run Tenant', 'dry.run@example.invalid',
                dry_run=True)
        self.assertEqual(result, {
            'status': 'dry_run',
            'dry_run': True,
            'would_create': True,
            'tenant_id': None,
            'tenant_name': 'Synthetic Dry Run Tenant',
            'user_id': None,
            'admin_email': 'dry.run@example.invalid',
            'role': 'admin',
            'one_time_credential': None,
            'credential_issued_once': False,
        })
        self.assertFalse(fresh_dir.exists())

    def test_provision_dry_run_existing_database_is_read_only_and_checks_duplicates(self):
        created = self.provisioner.provision(TENANT_NAME, EMAIL_A)
        self.provisioner.close()
        before_files = files_snapshot(self.tmp.name)
        with TenantProvisioner(self.data_dir, auth_iterations=1000) as provisioner:
            result = provisioner.provision(
                'Synthetic Another Tenant', 'another@example.invalid',
                dry_run=True)
            self.assertEqual(result['status'], 'dry_run')
            self.assertIsNone(result['one_time_credential'])
            self.assertIsNone(result['tenant_id'])
            self.assertEqual(result['tenant_name'], 'Synthetic Another Tenant')
            self.assertIn('admin_email', result)
            for name, email in (
                    (TENANT_NAME, 'new@example.invalid'),
                    ('Synthetic Different Name', EMAIL_A),
                    ('  ' + TENANT_NAME.casefold() + '  ', 'new2@example.invalid')):
                with self.subTest(name=name, email=email):
                    with self.assertRaises(ProvisioningError):
                        provisioner.provision(name, email, dry_run=True)
        self.assertEqual(files_snapshot(self.tmp.name), before_files)
        with sqlite3.connect(str(self.data_dir / 'auth.sqlite3')) as db:
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM tenants').fetchone()[0], 1)
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM users').fetchone()[0], 1)
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM tenant_access_state').fetchone()[0], 1)
        self.assertNotIn(created['one_time_credential'],
                         self.data_dir.joinpath('auth.sqlite3').read_bytes().decode(
                             'latin-1'))

    def test_duplicate_tenant_and_user_rerun_refused_without_side_effects(self):
        created = self.provisioner.provision(TENANT_NAME, EMAIL_A)
        credential = created['one_time_credential']
        self.provisioner.close()
        before_files = files_snapshot(self.tmp.name)
        with TenantProvisioner(self.data_dir, auth_iterations=1000) as provisioner:
            for name, email, expected in (
                    (TENANT_NAME, EMAIL_A, 're-run refused'),
                    (' ' + TENANT_NAME.upper() + ' ', 'other@example.invalid',
                     're-run refused'),
                    ('Synthetic Different Tenant', EMAIL_A.upper(),
                     'already has an account')):
                with self.subTest(name=name, email=email):
                    with self.assertRaises(ProvisioningError) as raised:
                        provisioner.provision(name, email)
                    self.assertIn(expected, str(raised.exception))
                    self.assertNotIn(credential, str(raised.exception))
                    self.assertNotIn(credential, repr(raised.exception))
        self.assertEqual(files_snapshot(self.tmp.name), before_files)
        with sqlite3.connect(str(self.data_dir / 'auth.sqlite3')) as db:
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM tenants').fetchone()[0], 1)
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM users').fetchone()[0], 1)
            provisioning_rows = db.execute(
                'SELECT * FROM tenant_provisioning').fetchall()
            self.assertEqual(len(provisioning_rows), 1)
            audit_count = db.execute(
                'SELECT COUNT(*) FROM auth_audit').fetchone()[0]
            self.assertGreaterEqual(audit_count, 2)
        store = TenantAuthStore(str(self.data_dir / 'auth.sqlite3'),
                                iterations=1000)
        try:
            self.assertEqual(store.authenticate(EMAIL_A, credential)[1]['user_id'],
                             created['user_id'])
        finally:
            store.close()

    def test_legacy_existing_tenant_and_email_rejected_before_any_write(self):
        # Create a tenant/user through the existing auth store only (no metadata).
        legacy_dir = Path(self.tmp.name) / 'legacy'
        legacy_dir.mkdir(mode=0o700)
        store = TenantAuthStore(str(legacy_dir / 'auth.sqlite3'),
                                iterations=1000)
        try:
            legacy_tenant = store.create_tenant('  Legacy Synthetic Tenant  ')
            legacy_credential = generate_one_time_credential()
            legacy_user = store.create_user(
                legacy_tenant, 'legacy.admin@example.invalid',
                legacy_credential, 'admin')
        finally:
            store.close()
        before = files_snapshot(legacy_dir)
        with TenantProvisioner(legacy_dir, auth_iterations=1000) as provisioner:
            for name, email, expected in (
                    ('legacy   synthetic   tenant',
                     'fresh.admin@example.invalid', 'already exists'),
                    ('Synthetic Fresh Tenant',
                     'legacy.admin@example.invalid', 'already has an account')):
                with self.subTest(name=name, email=email):
                    with self.assertRaises(ProvisioningError) as raised:
                        provisioner.provision(name, email)
                    self.assertIn(expected, str(raised.exception))
        self.assertEqual(files_snapshot(legacy_dir), before)
        with sqlite3.connect(str(legacy_dir / 'auth.sqlite3')) as db:
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM tenants').fetchone()[0], 1)
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM users').fetchone()[0], 1)
            self.assertEqual(db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
                " AND name='tenant_provisioning'").fetchone(), None)
            self.assertEqual(db.execute(
                'SELECT id FROM tenants WHERE id=?',
                (legacy_tenant,)).fetchone()[0], legacy_tenant)
            self.assertEqual(db.execute(
                'SELECT id FROM users WHERE id=?',
                (legacy_user,)).fetchone()[0], legacy_user)
        self.assertNotIn(legacy_credential, files_snapshot(legacy_dir)[
            'auth.sqlite3'].decode('latin-1'))

    def test_provisioning_survives_reopen_and_convenience_wrappers_work(self):
        created = provision_tenant(
            self.data_dir, TENANT_NAME, EMAIL_A, auth_iterations=1000)
        with TenantProvisioner(self.data_dir, auth_iterations=1000) as provisioner:
            self.assertEqual(provisioner.tenant_status(created['tenant_id']),
                             'active')
            token, principal = provisioner.authenticate(
                EMAIL_A, created['one_time_credential'])
            self.assertEqual(principal['tenant_id'], created['tenant_id'])
            self.assertEqual(principal['role'], 'admin')
            self.assertEqual(principal['user_id'], created['user_id'])
            self.assertTrue(token)
            disabled = disable_tenant(
                self.data_dir, created['tenant_id'], auth_iterations=1000)
            self.assertEqual(disabled['status'], 'disabled')
            self.assertEqual(provisioner.tenant_status(created['tenant_id']),
                             'disabled')
            with self.assertRaises(AuthError):
                provisioner.authenticate(EMAIL_A,
                                         created['one_time_credential'])
            enabled = enable_tenant(
                self.data_dir, created['tenant_id'], auth_iterations=1000)
            self.assertEqual(enabled['status'], 'active')
            self.assertEqual(provisioner.tenant_status(created['tenant_id']),
                             'active')
            self.assertEqual(
                provisioner.authenticate(EMAIL_A,
                                         created['one_time_credential'])[1]['user_id'],
                created['user_id'])

    def test_failed_user_creation_does_not_issue_or_leak_credential(self):
        fixed = CREDENTIAL_MARKER + '_SYNTHETIC_ONLY'
        with patch('corridor_lifeline.pilot_tenant_provisioning.secrets.token_urlsafe',
                   return_value=fixed) as token_urlsafe, \
             patch.object(TenantAuthStore, 'create_user',
                          side_effect=AuthError('That email already has an account')):
            with self.assertRaises(ProvisioningError) as raised:
                self.provisioner.provision(TENANT_NAME, EMAIL_A)
        token_urlsafe.assert_called_once()
        self.assertIn('already has an account', str(raised.exception))
        self.assertNotIn(fixed, str(raised.exception))
        self.assertNotIn(fixed, repr(raised.exception))
        # The just-created empty tenant was cleaned up rather than left orphaned.
        self.provisioner.close()
        store = TenantAuthStore(str(self.data_dir / 'auth.sqlite3'),
                                iterations=1000)
        try:
            with sqlite3.connect(str(self.data_dir / 'auth.sqlite3')) as db:
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM tenants').fetchone()[0], 0)
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM users').fetchone()[0], 0)
        finally:
            store.close()


class TenantDisableTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name) / 'auth-data'
        self.provisioner = TenantProvisioner(self.data_dir, auth_iterations=1000)
        self.addCleanup(self.provisioner.close)
        self.created = self.provisioner.provision(TENANT_NAME, EMAIL_A)
        self.tenant_id = self.created['tenant_id']
        self.credential = self.created['one_time_credential']
        self.direct = TenantAuthStore(
            str(self.data_dir / 'auth.sqlite3'), iterations=1000)
        self.addCleanup(self.direct.close)

    def test_disabled_tenant_cannot_authenticate_sessions_or_scope_then_enable_restores(self):
        token1, principal = self.direct.authenticate(EMAIL_A, self.credential)
        token2, _ = self.provisioner.authenticate(EMAIL_A, self.credential)
        result = self.provisioner.disable_tenant(self.tenant_id)
        self.assertEqual(result['status'], 'disabled')
        self.assertFalse(result['dry_run'])
        self.assertFalse(result['already_disabled'])
        self.assertEqual(result['users_disabled'], 1)
        self.assertEqual(result['sessions_revoked'], 2)
        self.assertEqual(result['would_disable_users'], 1)
        self.assertEqual(self.provisioner.tenant_status(self.tenant_id),
                         'disabled')

        # Existing TenantAuthStore login, session resolution and tenant guard
        # all reject a disabled tenant's user (generic error, no enumeration).
        for password in (self.credential, 'wrong-synthetic-password'):
            with self.assertRaises(AuthError) as raised:
                self.direct.authenticate(EMAIL_A, password)
            self.assertEqual(str(raised.exception), 'Invalid email or password')
        with self.assertRaises(AuthError) as wrapper_error:
            self.provisioner.authenticate(EMAIL_A, self.credential)
        self.assertEqual(str(wrapper_error.exception), 'Invalid email or password')
        for token in (token1, token2):
            with self.assertRaises(AuthError):
                self.direct.resolve_session(token)
        with self.assertRaises(AuthError):
            self.direct.require_tenant(principal, self.tenant_id)
        with sqlite3.connect(str(self.data_dir / 'auth.sqlite3')) as db:
            self.assertEqual(db.execute(
                'SELECT disabled, failed_attempts, locked_until FROM users'
                ' WHERE id=?', (self.created['user_id'],)).fetchone(),
                (1, 0, 0))
            self.assertEqual(db.execute(
                'SELECT status FROM tenant_access_state WHERE tenant_id=?',
                (self.tenant_id,)).fetchone(), ('disabled',))
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM tenant_auto_disabled_users'
                ' WHERE tenant_id=?', (self.tenant_id,)).fetchone(), (1,))
        self.assertTrue(self.direct.verify_audit_chain()['ok'])

        # Disable is idempotent and safe to re-run (no extra sessions/users).
        again = self.provisioner.disable_tenant(self.tenant_id)
        self.assertTrue(again['already_disabled'])
        self.assertEqual(again['users_disabled'], 0)
        self.assertEqual(again['sessions_revoked'], 0)
        # Enable restores only users disabled by this tenant disable; old
        # sessions stay revoked and the original one-time credential works.
        enabled = self.provisioner.enable_tenant(self.tenant_id)
        self.assertEqual(enabled['status'], 'active')
        self.assertFalse(enabled['already_active'])
        self.assertEqual(enabled['users_enabled'], 1)
        self.assertEqual(self.provisioner.tenant_status(self.tenant_id),
                         'active')
        with sqlite3.connect(str(self.data_dir / 'auth.sqlite3')) as db:
            self.assertEqual(db.execute(
                'SELECT disabled FROM users WHERE id=?',
                (self.created['user_id'],)).fetchone(), (0,))
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM tenant_auto_disabled_users'
                ' WHERE tenant_id=?', (self.tenant_id,)).fetchone(), (0,))
            self.assertEqual(db.execute(
                'SELECT status, disabled_at FROM tenant_access_state'
                ' WHERE tenant_id=?', (self.tenant_id,)).fetchone(),
                ('active', None))
        revived, revived_principal = self.direct.authenticate(
            EMAIL_A, self.credential)
        self.assertEqual(revived_principal['user_id'], self.created['user_id'])
        self.assertTrue(revived)
        for old_token in (token1, token2):
            with self.assertRaises(AuthError):
                self.direct.resolve_session(old_token)
        self.assertEqual(
            self.provisioner.authenticate(EMAIL_A, self.credential)[1]['user_id'],
            self.created['user_id'])
        again_enable = self.provisioner.enable_tenant(self.tenant_id)
        self.assertTrue(again_enable['already_active'])
        self.assertEqual(again_enable['users_enabled'], 0)
        events = [row['event'] for row in
                  self.direct.audit_for_tenant(self.tenant_id)]
        self.assertIn('user_disabled', events)
        self.assertIn('user_enabled', events)
        self.assertTrue(self.direct.verify_audit_chain()['ok'])

    def test_disable_and_enable_dry_run_write_nothing(self):
        token, _ = self.direct.authenticate(EMAIL_A, self.credential)
        with sqlite3.connect(str(self.data_dir / 'auth.sqlite3')) as db:
            before_rows = (
                db.execute('SELECT id, disabled, failed_attempts, locked_until'
                           ' FROM users ORDER BY id').fetchall(),
                db.execute('SELECT * FROM tenant_access_state ORDER BY tenant_id').fetchall(),
                db.execute('SELECT * FROM tenant_auto_disabled_users').fetchall(),
                db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0],
                db.execute('SELECT COUNT(*) FROM auth_audit').fetchone()[0],
            )
        plan = self.provisioner.disable_tenant(self.tenant_id, dry_run=True)
        self.assertEqual(plan['status'], 'dry_run')
        self.assertTrue(plan['dry_run'])
        self.assertFalse(plan['already_disabled'])
        self.assertEqual(plan['would_disable_users'], 1)
        self.assertEqual(plan['users_disabled'], 0)
        self.assertEqual(plan['sessions_revoked'], 0)
        with sqlite3.connect(str(self.data_dir / 'auth.sqlite3')) as db:
            after_rows = (
                db.execute('SELECT id, disabled, failed_attempts, locked_until'
                           ' FROM users ORDER BY id').fetchall(),
                db.execute('SELECT * FROM tenant_access_state ORDER BY tenant_id').fetchall(),
                db.execute('SELECT * FROM tenant_auto_disabled_users').fetchall(),
                db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0],
                db.execute('SELECT COUNT(*) FROM auth_audit').fetchone()[0],
            )
        self.assertEqual(after_rows, before_rows)
        self.assertEqual(self.direct.resolve_session(token)['user_id'],
                         self.created['user_id'])
        self.assertEqual(
            self.provisioner.authenticate(EMAIL_A, self.credential)[1]['user_id'],
            self.created['user_id'])
        enable_plan = self.provisioner.enable_tenant(self.tenant_id, dry_run=True)
        self.assertEqual(enable_plan['status'], 'dry_run')
        self.assertTrue(enable_plan['dry_run'])
        self.assertTrue(enable_plan['already_active'])
        self.assertEqual(enable_plan['would_enable_users'], 0)
        self.assertEqual(enable_plan['users_enabled'], 0)

    def test_disable_respects_independently_disabled_users_and_manual_reenable_is_blocked(self):
        member_password = generate_one_time_credential()
        member_email = 'synthetic.member@example.invalid'
        member_id = self.direct.create_user(
            self.tenant_id, member_email, member_password, 'member')
        self.direct.disable_user(self.tenant_id, member_email)
        result = self.provisioner.disable_tenant(self.tenant_id)
        self.assertEqual(result['users_disabled'], 1)
        with sqlite3.connect(str(self.data_dir / 'auth.sqlite3')) as db:
            auto_ids = [row[0] for row in db.execute(
                'SELECT user_id FROM tenant_auto_disabled_users WHERE tenant_id=?',
                (self.tenant_id,)).fetchall()]
            self.assertEqual(auto_ids, [self.created['user_id']])
            self.assertNotIn(member_id, auto_ids)
        # Even if an operator manually re-enables a user while tenant disabled,
        # the module wrapper still rejects login; re-running disable is safe.
        self.direct.enable_user(self.tenant_id, EMAIL_A)
        with self.assertRaises(AuthError) as raised:
            self.provisioner.authenticate(EMAIL_A, self.credential)
        self.assertEqual(str(raised.exception), 'Invalid email or password')
        second = self.provisioner.disable_tenant(self.tenant_id)
        self.assertTrue(second['already_disabled'])
        self.assertEqual(second['users_disabled'], 1)
        with self.assertRaises(AuthError):
            self.direct.authenticate(EMAIL_A, self.credential)

        # Enable restores the admin auto-disabled by the tenant state, but the
        # independently disabled member remains disabled.
        self.provisioner.enable_tenant(self.tenant_id)
        self.assertEqual(
            self.provisioner.authenticate(EMAIL_A, self.credential)[1]['user_id'],
            self.created['user_id'])
        with self.assertRaises(AuthError):
            self.direct.authenticate(member_email, member_password)

    def test_disable_enable_unknown_tenant_rejected_without_creating_files(self):
        with tempfile.TemporaryDirectory() as directory:
            fresh = Path(directory) / 'never-created'
            with TenantProvisioner(fresh, auth_iterations=1000) as provisioner:
                for method in (provisioner.disable_tenant,
                               provisioner.enable_tenant):
                    for dry_run in (False, True):
                        for bad in ('', None, 'ten_missing', 7):
                            with self.subTest(method=method.__name__,
                                              dry_run=dry_run, bad=bad):
                                with self.assertRaises(ProvisioningError):
                                    method(bad, dry_run=dry_run)
            self.assertFalse(fresh.exists())

    def test_legacy_tenant_without_provisioning_metadata_can_be_disabled_and_enabled(self):
        legacy_dir = Path(self.tmp.name) / 'legacy-disable'
        legacy_dir.mkdir(mode=0o700)
        store = TenantAuthStore(str(legacy_dir / 'auth.sqlite3'),
                                iterations=1000)
        try:
            tenant_id = store.create_tenant('Synthetic Legacy Disable Tenant')
            credential = generate_one_time_credential()
            user_id = store.create_user(
                tenant_id, 'legacy.disable@example.invalid', credential, 'admin')
        finally:
            store.close()
        with TenantProvisioner(legacy_dir, auth_iterations=1000) as provisioner:
            self.assertEqual(provisioner.tenant_status(tenant_id), 'active')
            disabled = provisioner.disable_tenant(tenant_id)
            self.assertEqual(disabled['status'], 'disabled')
            self.assertEqual(disabled['users_disabled'], 1)
            self.assertEqual(provisioner.tenant_status(tenant_id), 'disabled')
            store = TenantAuthStore(str(legacy_dir / 'auth.sqlite3'),
                                    iterations=1000)
            try:
                with self.assertRaises(AuthError):
                    store.authenticate(
                        'legacy.disable@example.invalid', credential)
            finally:
                store.close()
            enabled = provisioner.enable_tenant(tenant_id)
            self.assertEqual(enabled['status'], 'active')
            self.assertEqual(enabled['users_enabled'], 1)
            self.assertEqual(provisioner.tenant_status(tenant_id), 'active')
            token, principal = provisioner.authenticate(
                'legacy.disable@example.invalid', credential)
            self.assertEqual(principal['user_id'], user_id)
            self.assertTrue(token)


class ProvisioningCLITests(unittest.TestCase):
    def test_module_cli_dry_run_real_once_and_rerun_refusal(self):
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory) / 'cli-data'
            dry_stdout, dry_stderr = io.StringIO(), io.StringIO()
            with redirect_stdout(dry_stdout), redirect_stderr(dry_stderr):
                code = provision.main([
                    '--data-dir', str(data_dir), 'provision-tenant',
                    '--name', TENANT_NAME, '--admin-email', EMAIL_A,
                    '--dry-run'])
            self.assertEqual(code, 0)
            self.assertEqual(dry_stderr.getvalue(), '')
            dry = json.loads(dry_stdout.getvalue())
            self.assertTrue(dry['dry_run'])
            self.assertIsNone(dry['one_time_credential'])
            self.assertFalse(data_dir.exists())

            real_stdout, real_stderr = io.StringIO(), io.StringIO()
            with redirect_stdout(real_stdout), redirect_stderr(real_stderr):
                code = provision.main([
                    '--data-dir', str(data_dir), 'provision-tenant',
                    '--name', TENANT_NAME, '--admin-email', EMAIL_A])
            self.assertEqual(code, 0)
            self.assertEqual(real_stderr.getvalue(), '')
            result = json.loads(real_stdout.getvalue())
            credential = result['one_time_credential']
            self.assertEqual(result['status'], 'provisioned')
            self.assertTrue(credential.startswith(provision.CREDENTIAL_PREFIX))
            self.assertEqual(real_stdout.getvalue().count(credential), 1)
            self.assertNotIn(credential, real_stderr.getvalue())

            rerun_stdout, rerun_stderr = io.StringIO(), io.StringIO()
            with self.assertRaises(SystemExit) as raised:
                with redirect_stdout(rerun_stdout), redirect_stderr(rerun_stderr):
                    provision.main([
                        '--data-dir', str(data_dir), 'provision-tenant',
                        '--name', TENANT_NAME, '--admin-email', EMAIL_A])
            self.assertEqual(raised.exception.code, 2)
            self.assertEqual(rerun_stdout.getvalue(), '')
            self.assertIn('re-run refused', rerun_stderr.getvalue())
            self.assertNotIn(credential, rerun_stderr.getvalue())

    def test_module_cli_disable_enable_dry_run_and_errors_are_credential_free(self):
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory) / 'cli-lifecycle'
            created = provision_tenant(
                data_dir, TENANT_NAME, EMAIL_A, auth_iterations=1000)
            tenant_id = created['tenant_id']
            credential = created['one_time_credential']
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = provision.main([
                    '--data-dir', str(data_dir), 'disable-tenant',
                    '--tenant-id', tenant_id, '--dry-run'])
            self.assertEqual(code, 0)
            self.assertEqual(err.getvalue(), '')
            plan = json.loads(out.getvalue())
            self.assertTrue(plan['dry_run'])
            self.assertEqual(plan['would_disable_users'], 1)
            self.assertNotIn(credential, out.getvalue() + err.getvalue())
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = provision.main([
                    '--data-dir', str(data_dir), 'disable-tenant',
                    '--tenant-id', tenant_id])
            self.assertEqual(code, 0)
            self.assertEqual(err.getvalue(), '')
            self.assertEqual(json.loads(out.getvalue())['status'], 'disabled')
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = provision.main([
                    '--data-dir', str(data_dir), 'enable-tenant',
                    '--tenant-id', tenant_id])
            self.assertEqual(code, 0)
            self.assertEqual(err.getvalue(), '')
            self.assertEqual(json.loads(out.getvalue())['status'], 'active')
            bad_out, bad_err = io.StringIO(), io.StringIO()
            with self.assertRaises(SystemExit) as raised:
                with redirect_stdout(bad_out), redirect_stderr(bad_err):
                    provision.main([
                        '--data-dir', str(data_dir), 'provision-tenant',
                        '--name', 'Synthetic Invalid Email Probe',
                        '--admin-email', 'not-an-email'])
            self.assertEqual(raised.exception.code, 2)
            self.assertEqual(bad_out.getvalue(), '')
            self.assertIn('A valid email is required', bad_err.getvalue())
            self.assertNotIn(credential, bad_out.getvalue() + bad_err.getvalue())


if __name__ == '__main__':
    unittest.main()

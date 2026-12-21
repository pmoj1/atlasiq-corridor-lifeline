"""Founder-run pilot tenant provisioning backend (A296, stdlib only).

This module adds the missing founder provisioning flow around the existing
``TenantAuthStore`` without editing ``tenant_auth.py`` or ``mining_server.py``:

* ``TenantProvisioner.provision(tenant_name, admin_email, dry_run=False)``
  creates one isolated tenant plus its first ``admin`` user. The password is a
  cryptographically generated one-time credential returned exactly once in the
  result (and, when the optional module CLI is used, printed once to stdout).
  Only the existing PBKDF2 password hash is stored in ``auth.sqlite3``; the
  plaintext credential is never written to a table, audit row, log or error.
* Duplicate tenant names (normalized case/whitespace) and duplicate emails
  (global unique-account rule) are rejected before any write. Re-running the
  same provisioning request is explicitly refused rather than silently
  re-issuing or rotating a credential.
* Provisioning state and tenant access state live in new tables inside the
  existing private ``auth.sqlite3`` file so existing backup/restore sets include
  them without adding another database file. No credential is stored there.
* ``disable_tenant`` disables every currently active user of the tenant through
  the existing tenant-scoped ``TenantAuthStore.disable_user`` API (revoking
  sessions and writing the existing auth audit rows), records the tenant as
  disabled, and remembers only auto-disabled user ids so ``enable_tenant``
  restores those users without re-enabling users an operator had disabled.
  ``TenantProvisioner.authenticate`` additionally rejects a tenant marked
  disabled as defense in depth. ``pilot_login``/CLI wiring points are listed in
  the A296 DONE evidence; this lane intentionally does not edit them.
* ``dry_run=True`` validates inputs and duplicate/existing state using read-only
  SQLite access only, returns a plan, never returns a credential and writes
  nothing (no data directory, database, journal, table or row is created).
* The optional ``python -m corridor_lifeline.pilot_tenant_provisioning`` CLI is
  self-contained in this new module and returns credential material on stdout
  once; no email is sent and no network, provider or package-install action is
  performed.

Known boundary (honest): ``TenantAuthStore`` has no first-login password
rotation flag in this lane's allowed files, so the generated credential is a
password returned once and stored hashed; it remains valid until an operator
runs password reset. Future CLI/HTTP wiring should gate account creation and
login on ``tenant_status`` and should never log provisioning results.

Synthetic/local tests only. Pilot readiness remains **NOT YET READY FOR PILOTS**.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time

from .tenant_auth import (
    AuthError, TenantAuthStore, prepare_private_directory,
)

MAX_TENANT_NAME = 160
MAX_EMAIL = 254
CREDENTIAL_PREFIX = 'otc_'
CREDENTIAL_BYTES = 24
PROVISIONING_TABLE = 'tenant_provisioning'
ACCESS_STATE_TABLE = 'tenant_access_state'
AUTO_DISABLED_TABLE = 'tenant_auto_disabled_users'
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PROVISION_LOCK = threading.RLock()

_METADATA_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS tenant_provisioning ("
    " tenant_id TEXT PRIMARY KEY,"
    " name_key TEXT NOT NULL UNIQUE,"
    " tenant_name TEXT NOT NULL,"
    " admin_email TEXT NOT NULL UNIQUE,"
    " admin_user_id TEXT NOT NULL,"
    " provisioned_at REAL NOT NULL);"
    " CREATE TABLE IF NOT EXISTS tenant_access_state ("
    " tenant_id TEXT PRIMARY KEY,"
    " status TEXT NOT NULL CHECK(status IN ('active','disabled')),"
    " updated_at REAL NOT NULL,"
    " disabled_at REAL);"
    " CREATE TABLE IF NOT EXISTS tenant_auto_disabled_users ("
    " tenant_id TEXT NOT NULL,"
    " user_id TEXT NOT NULL,"
    " PRIMARY KEY(tenant_id, user_id));"
)


class ProvisioningError(ValueError):
    """Safe founder-facing provisioning refusal/validation error."""


def _name_key(name):
    return ' '.join(name.split()).casefold()


def _clean_tenant_name(name):
    if not isinstance(name, str):
        raise ProvisioningError('Tenant name is required')
    cleaned = name.strip()
    if not cleaned:
        raise ProvisioningError('Tenant name is required')
    if len(cleaned) > MAX_TENANT_NAME:
        raise ProvisioningError(
            f'Tenant name must be {MAX_TENANT_NAME} characters or fewer')
    if any(ord(char) < 32 or ord(char) == 127 for char in cleaned):
        raise ProvisioningError('Tenant name contains unsupported control characters')
    return cleaned


def _clean_email(email):
    if not isinstance(email, str):
        raise ProvisioningError('A valid email is required')
    cleaned = email.strip().lower()
    if (not cleaned or len(cleaned) > MAX_EMAIL
            or not _EMAIL.match(cleaned)
            or any(ord(char) < 32 or ord(char) == 127 for char in cleaned)):
        raise ProvisioningError('A valid email is required')
    return cleaned


def generate_one_time_credential():
    """Return a fresh high-entropy credential suitable for one-time display."""
    return CREDENTIAL_PREFIX + secrets.token_urlsafe(CREDENTIAL_BYTES)


def _table_exists(db, name):
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone() is not None


class TenantProvisioner:
    """Founder-run provisioning flow backed by the existing auth database."""

    def __init__(self, data_dir, *, auth_iterations=None):
        self.data_dir = Path(data_dir)
        self.auth_path = self.data_dir / 'auth.sqlite3'
        self.auth_iterations = auth_iterations
        self._auth = None
        self._meta = None
        self._closed = False

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()
        return False

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self._meta is not None:
            try:
                self._meta.close()
            except sqlite3.Error:
                pass
            self._meta = None
        if self._auth is not None:
            try:
                self._auth.close()
            except sqlite3.Error:
                pass
            self._auth = None

    def _inspect_readonly(self):
        """Read existing auth state without creating files or schema.

        Returns an empty inventory when the auth database does not exist yet.
        """
        if self.auth_path.is_symlink():
            raise ProvisioningError('Provisioning store unavailable')
        if not self.auth_path.exists():
            return {
                'exists': False, 'tenants': [], 'users': [], 'provisioning': [],
                'states': {}, 'auto_disabled': [],
            }
        if not self.auth_path.is_file():
            raise ProvisioningError('Provisioning store unavailable')
        uri = self.auth_path.resolve().as_uri() + '?mode=ro'
        try:
            db = sqlite3.connect(uri, uri=True, timeout=2)
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA query_only=ON')
        except sqlite3.Error:
            raise ProvisioningError('Provisioning store unavailable') from None
        try:
            tenants = []
            users = []
            provisioning = []
            states = {}
            auto_disabled = []
            if _table_exists(db, 'tenants'):
                tenants = [{'id': row['id'], 'name': row['name']}
                           for row in db.execute(
                               'SELECT id, name FROM tenants ORDER BY id').fetchall()]
            if _table_exists(db, 'users'):
                users = [{
                    'id': row['id'], 'tenant_id': row['tenant_id'],
                    'email': row['email'], 'disabled': int(row['disabled']),
                } for row in db.execute(
                    'SELECT id, tenant_id, email, disabled FROM users ORDER BY id'
                ).fetchall()]
            if _table_exists(db, PROVISIONING_TABLE):
                provisioning = [{
                    'tenant_id': row['tenant_id'],
                    'name_key': row['name_key'],
                    'tenant_name': row['tenant_name'],
                    'admin_email': row['admin_email'],
                    'admin_user_id': row['admin_user_id'],
                } for row in db.execute(
                    'SELECT tenant_id, name_key, tenant_name, admin_email,'
                    ' admin_user_id FROM tenant_provisioning ORDER BY tenant_id'
                ).fetchall()]
            if _table_exists(db, ACCESS_STATE_TABLE):
                for row in db.execute(
                        'SELECT tenant_id, status FROM tenant_access_state'
                        ' ORDER BY tenant_id').fetchall():
                    states[row['tenant_id']] = row['status']
            if _table_exists(db, AUTO_DISABLED_TABLE):
                auto_disabled = [{
                    'tenant_id': row['tenant_id'], 'user_id': row['user_id'],
                } for row in db.execute(
                    'SELECT tenant_id, user_id FROM tenant_auto_disabled_users'
                    ' ORDER BY tenant_id, user_id').fetchall()]
            return {
                'exists': True, 'tenants': tenants, 'users': users,
                'provisioning': provisioning, 'states': states,
                'auto_disabled': auto_disabled,
            }
        except sqlite3.Error:
            raise ProvisioningError('Provisioning store unavailable') from None
        finally:
            db.close()

    @staticmethod
    def _check_duplicates(inventory, name_key, email):
        for row in inventory['provisioning']:
            if row['name_key'] == name_key:
                raise ProvisioningError(
                    'Tenant provisioning already exists for that name; re-run refused')
        for row in inventory['provisioning']:
            if row['admin_email'].strip().lower() == email:
                raise ProvisioningError('That email already has an account')
        for tenant in inventory['tenants']:
            if _name_key(tenant['name']) == name_key:
                raise ProvisioningError('A tenant with that name already exists')
        for user in inventory['users']:
            if isinstance(user['email'], str) and user['email'].strip().lower() == email:
                raise ProvisioningError('That email already has an account')

    def _open_auth(self):
        if self._closed:
            raise ProvisioningError('Provisioner is closed')
        if self._auth is not None:
            return self._auth
        prepare_private_directory(self.data_dir)
        kwargs = ({} if self.auth_iterations is None
                  else {'iterations': int(self.auth_iterations)})
        auth = TenantAuthStore(str(self.auth_path), **kwargs)
        meta = sqlite3.connect(str(self.auth_path), timeout=5, check_same_thread=False)
        meta.row_factory = sqlite3.Row
        meta.execute('PRAGMA busy_timeout=5000')
        try:
            meta.executescript(_METADATA_SCHEMA)
            meta.commit()
        except Exception:
            meta.close()
            auth.close()
            raise
        self._auth = auth
        self._meta = meta
        return auth

    def _cleanup_created_tenant(self, tenant_id):
        """Best-effort removal of a just-created empty tenant on failed setup."""
        if self._meta is None:
            return
        try:
            self._meta.execute('BEGIN IMMEDIATE')
            self._meta.execute(
                "DELETE FROM tenants WHERE id=?"
                " AND NOT EXISTS (SELECT 1 FROM users WHERE tenant_id=?)",
                (tenant_id, tenant_id))
            self._meta.commit()
        except sqlite3.Error:
            try:
                self._meta.rollback()
            except sqlite3.Error:
                pass

    def provision(self, tenant_name, admin_email, *, dry_run=False):
        """Provision one tenant + first admin user with a one-time credential.

        Duplicate tenant names/emails and provisioning re-runs are explicitly
        refused before any write. ``dry_run=True`` performs read-only checks and
        returns a plan with ``one_time_credential: None`` without writing any
        file, schema or row.
        """
        name = _clean_tenant_name(tenant_name)
        email = _clean_email(admin_email)
        name_key = _name_key(name)
        with _PROVISION_LOCK:
            inventory = self._inspect_readonly()
            self._check_duplicates(inventory, name_key, email)
            if dry_run:
                return {
                    'status': 'dry_run',
                    'dry_run': True,
                    'would_create': True,
                    'tenant_id': None,
                    'tenant_name': name,
                    'user_id': None,
                    'admin_email': email,
                    'role': 'admin',
                    'one_time_credential': None,
                    'credential_issued_once': False,
                }
            credential = generate_one_time_credential()
            try:
                auth = self._open_auth()
                # Re-check on the metadata connection after opening the store
                # to close any local race before identity rows are inserted.
                self._check_duplicates(self._inspect_readonly(), name_key, email)
                tenant_id = auth.create_tenant(name)
                try:
                    user_id = auth.create_user(
                        tenant_id, email, credential, 'admin')
                except Exception:
                    self._cleanup_created_tenant(tenant_id)
                    raise
                now = time.time()
                try:
                    self._meta.execute('BEGIN IMMEDIATE')
                    self._meta.execute(
                        "INSERT INTO tenant_provisioning(tenant_id, name_key,"
                        " tenant_name, admin_email, admin_user_id, provisioned_at)"
                        " VALUES(?,?,?,?,?,?)",
                        (tenant_id, name_key, name, email, user_id, now))
                    self._meta.execute(
                        "INSERT INTO tenant_access_state(tenant_id, status,"
                        " updated_at, disabled_at) VALUES(?, 'active', ?, NULL)",
                        (tenant_id, now))
                    self._meta.commit()
                except Exception:
                    try:
                        self._meta.rollback()
                    except sqlite3.Error:
                        pass
                    raise ProvisioningError(
                        'Provisioning metadata could not be recorded; no credential issued') from None
            except ProvisioningError:
                raise
            except AuthError as exc:
                raise ProvisioningError(str(exc)) from None
            except (OSError, sqlite3.Error):
                raise ProvisioningError(
                    'Provisioning storage unavailable; no successful provision confirmed') from None
            return {
                'status': 'provisioned',
                'dry_run': False,
                'would_create': False,
                'tenant_id': tenant_id,
                'tenant_name': name,
                'user_id': user_id,
                'admin_email': email,
                'role': 'admin',
                'one_time_credential': credential,
                'credential_issued_once': True,
            }

    def tenant_status(self, tenant_id):
        """Return ``'active'``/``'disabled'`` for an existing tenant, else None."""
        if not isinstance(tenant_id, str) or not tenant_id:
            return None
        inventory = self._inspect_readonly()
        if not any(row['id'] == tenant_id for row in inventory['tenants']):
            return None
        return inventory['states'].get(tenant_id, 'active')

    def disable_tenant(self, tenant_id, *, dry_run=False):
        """Disable one existing tenant and all its currently active users."""
        if not isinstance(tenant_id, str) or not tenant_id:
            raise ProvisioningError('Tenant not found')
        with _PROVISION_LOCK:
            inventory = self._inspect_readonly()
            if not any(row['id'] == tenant_id for row in inventory['tenants']):
                raise ProvisioningError('Tenant not found')
            previous = inventory['states'].get(tenant_id, 'active')
            active_users = [user for user in inventory['users']
                            if user['tenant_id'] == tenant_id
                            and not user['disabled']]
            if dry_run:
                return {
                    'status': 'dry_run',
                    'dry_run': True,
                    'tenant_id': tenant_id,
                    'previous_status': previous,
                    'already_disabled': previous == 'disabled',
                    'would_disable_users': len(active_users),
                    'users_disabled': 0,
                    'sessions_revoked': 0,
                }
            self._open_auth()
            now = time.time()
            try:
                self._meta.execute('BEGIN IMMEDIATE')
                row = self._meta.execute(
                    "SELECT status FROM tenant_access_state WHERE tenant_id=?",
                    (tenant_id,)).fetchone()
                already_disabled = bool(row and row['status'] == 'disabled')
                self._meta.execute(
                    "INSERT INTO tenant_access_state(tenant_id, status, updated_at,"
                    " disabled_at) VALUES(?, 'disabled', ?, ?)"
                    " ON CONFLICT(tenant_id) DO UPDATE SET"
                    " status='disabled', updated_at=excluded.updated_at,"
                    " disabled_at=COALESCE(tenant_access_state.disabled_at,"
                    " excluded.disabled_at)",
                    (tenant_id, now, now))
                users = self._meta.execute(
                    "SELECT id, email, disabled FROM users WHERE tenant_id=?"
                    " ORDER BY id", (tenant_id,)).fetchall()
                self._meta.commit()
            except sqlite3.Error:
                try:
                    self._meta.rollback()
                except sqlite3.Error:
                    pass
                raise ProvisioningError(
                    'Provisioning storage unavailable; tenant was not confirmed disabled') from None
            users_disabled = 0
            sessions_revoked = 0
            try:
                for user in users:
                    if user['disabled']:
                        continue
                    outcome = self._auth.disable_user(tenant_id, user['email'])
                    users_disabled += 1
                    sessions_revoked += int(outcome.get('sessions_revoked', 0))
                    self._meta.execute(
                        "INSERT OR IGNORE INTO tenant_auto_disabled_users"
                        "(tenant_id, user_id) VALUES(?,?)",
                        (tenant_id, user['id']))
                    self._meta.commit()
            except AuthError:
                raise ProvisioningError(
                    'Tenant disable was not fully confirmed; retry is safe') from None
            except sqlite3.Error:
                raise ProvisioningError(
                    'Provisioning storage unavailable; tenant disable recorded; retry is safe') from None
            return {
                'status': 'disabled',
                'dry_run': False,
                'tenant_id': tenant_id,
                'previous_status': previous,
                'already_disabled': already_disabled,
                'would_disable_users': users_disabled,
                'users_disabled': users_disabled,
                'sessions_revoked': sessions_revoked,
            }

    def enable_tenant(self, tenant_id, *, dry_run=False):
        """Re-activate one tenant and restore users disabled by disable_tenant."""
        if not isinstance(tenant_id, str) or not tenant_id:
            raise ProvisioningError('Tenant not found')
        with _PROVISION_LOCK:
            inventory = self._inspect_readonly()
            if not any(row['id'] == tenant_id for row in inventory['tenants']):
                raise ProvisioningError('Tenant not found')
            previous = inventory['states'].get(tenant_id, 'active')
            users_by_id = {user['id']: user for user in inventory['users']}
            auto_ids = [row['user_id'] for row in inventory['auto_disabled']
                        if row['tenant_id'] == tenant_id]
            to_enable = [auto_id for auto_id in auto_ids
                         if auto_id in users_by_id and users_by_id[auto_id]['disabled']]
            if dry_run:
                return {
                    'status': 'dry_run',
                    'dry_run': True,
                    'tenant_id': tenant_id,
                    'previous_status': previous,
                    'already_active': previous == 'active',
                    'would_enable_users': len(to_enable),
                    'users_enabled': 0,
                }
            self._open_auth()
            now = time.time()
            try:
                self._meta.execute('BEGIN IMMEDIATE')
                row = self._meta.execute(
                    "SELECT status FROM tenant_access_state WHERE tenant_id=?",
                    (tenant_id,)).fetchone()
                already_active = bool(row is None or row['status'] == 'active')
                self._meta.execute(
                    "INSERT INTO tenant_access_state(tenant_id, status, updated_at,"
                    " disabled_at) VALUES(?, 'active', ?, NULL)"
                    " ON CONFLICT(tenant_id) DO UPDATE SET"
                    " status='active', updated_at=excluded.updated_at,"
                    " disabled_at=NULL",
                    (tenant_id, now))
                self._meta.commit()
            except sqlite3.Error:
                try:
                    self._meta.rollback()
                except sqlite3.Error:
                    pass
                raise ProvisioningError(
                    'Provisioning storage unavailable; tenant was not confirmed active') from None
            users_enabled = 0
            try:
                auto_rows = self._meta.execute(
                    "SELECT user_id FROM tenant_auto_disabled_users WHERE tenant_id=?"
                    " ORDER BY user_id", (tenant_id,)).fetchall()
                for row in auto_rows:
                    user = self._meta.execute(
                        "SELECT id, email, disabled FROM users WHERE id=? AND tenant_id=?",
                        (row['user_id'], tenant_id)).fetchone()
                    if user is not None and user['disabled']:
                        self._auth.enable_user(tenant_id, user['email'])
                        users_enabled += 1
                self._meta.execute(
                    "DELETE FROM tenant_auto_disabled_users WHERE tenant_id=?",
                    (tenant_id,))
                self._meta.commit()
            except AuthError:
                raise ProvisioningError(
                    'Tenant enable was not fully confirmed; retry is safe') from None
            except sqlite3.Error:
                raise ProvisioningError(
                    'Provisioning storage unavailable; tenant enable recorded; retry is safe') from None
            return {
                'status': 'active',
                'dry_run': False,
                'tenant_id': tenant_id,
                'previous_status': previous,
                'already_active': already_active,
                'would_enable_users': users_enabled,
                'users_enabled': users_enabled,
            }

    def authenticate(self, email, password):
        """Tenant-aware login check; blocks tenants marked disabled.

        Existing tenant users are also disabled through ``TenantAuthStore`` so
        the current HTTP login route rejects them even without this wrapper.
        """
        if not isinstance(email, str):
            raise AuthError('Invalid email or password')
        clean_email = email.strip().lower()
        if not clean_email or not self.auth_path.exists():
            raise AuthError('Invalid email or password')
        with _PROVISION_LOCK:
            inventory = self._inspect_readonly()
            for user in inventory['users']:
                if (isinstance(user['email'], str)
                        and user['email'].strip().lower() == clean_email
                        and inventory['states'].get(user['tenant_id']) == 'disabled'):
                    raise AuthError('Invalid email or password')
            auth = self._open_auth()
            return auth.authenticate(clean_email, password)


def provision_tenant(data_dir, tenant_name, admin_email, *, dry_run=False,
                     auth_iterations=None):
    """Convenience wrapper for a founder provision run."""
    with TenantProvisioner(data_dir, auth_iterations=auth_iterations) as provisioner:
        return provisioner.provision(tenant_name, admin_email, dry_run=dry_run)


def disable_tenant(data_dir, tenant_id, *, dry_run=False, auth_iterations=None):
    """Convenience wrapper to disable one tenant."""
    with TenantProvisioner(data_dir, auth_iterations=auth_iterations) as provisioner:
        return provisioner.disable_tenant(tenant_id, dry_run=dry_run)


def enable_tenant(data_dir, tenant_id, *, dry_run=False, auth_iterations=None):
    """Convenience wrapper to re-enable one tenant."""
    with TenantProvisioner(data_dir, auth_iterations=auth_iterations) as provisioner:
        return provisioner.enable_tenant(tenant_id, dry_run=dry_run)


def main(argv=None):
    """Founder-only module CLI; prints the provisioning result JSON once."""
    parser = argparse.ArgumentParser(
        description='Founder-run AtlasIQ pilot tenant provisioning')
    parser.add_argument(
        '--data-dir', default=os.environ.get('ATLASIQ_DATA_DIR', 'output/mining'))
    commands = parser.add_subparsers(dest='command', required=True)
    provision = commands.add_parser(
        'provision-tenant',
        help='Create one tenant + first admin with a one-time credential')
    provision.add_argument('--name', required=True)
    provision.add_argument('--admin-email', required=True)
    provision.add_argument('--dry-run', action='store_true')
    disable = commands.add_parser(
        'disable-tenant', help='Disable an existing tenant and its active users')
    disable.add_argument('--tenant-id', required=True)
    disable.add_argument('--dry-run', action='store_true')
    enable = commands.add_parser(
        'enable-tenant', help='Re-activate a disabled tenant')
    enable.add_argument('--tenant-id', required=True)
    enable.add_argument('--dry-run', action='store_true')
    args = parser.parse_args(argv)
    try:
        with TenantProvisioner(args.data_dir) as provisioner:
            if args.command == 'provision-tenant':
                result = provisioner.provision(
                    args.name, args.admin_email, dry_run=args.dry_run)
            elif args.command == 'disable-tenant':
                result = provisioner.disable_tenant(
                    args.tenant_id, dry_run=args.dry_run)
            else:
                result = provisioner.enable_tenant(
                    args.tenant_id, dry_run=args.dry_run)
    except (ProvisioningError, AuthError, ValueError, OSError) as exc:
        parser.exit(2, f'Not completed: {exc}\n')
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    main()

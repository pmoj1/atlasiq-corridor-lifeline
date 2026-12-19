"""Pilot tenant/user provisioning CLI (stdlib only; no default credentials).

Usage:
  python -m corridor_lifeline.pilot_admin --data-dir output/mining create-tenant --name "Operator A"
  python -m corridor_lifeline.pilot_admin --data-dir output/mining create-user \
      --tenant-id ten_... --email user@example.com --role member

Passwords are read from a hidden prompt (never a CLI argument, environment
value, log line or JSON response). Accounts created here sign in through the
pilot HTTP namespace `POST /api/pilot/login`.
"""
import argparse
import getpass
import json
import os
from pathlib import Path

from .tenant_auth import AuthError, TenantAuthStore, prepare_private_directory


def _auth(data_dir):
    directory = prepare_private_directory(Path(data_dir))
    return TenantAuthStore(str(directory / "auth.sqlite3"))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Provision AtlasIQ pilot tenants and users")
    parser.add_argument("--data-dir", default=os.environ.get("ATLASIQ_DATA_DIR", "output/mining"))
    commands = parser.add_subparsers(dest="command", required=True)
    tenant = commands.add_parser("create-tenant", help="Create an isolated pilot tenant")
    tenant.add_argument("--name", required=True)
    user = commands.add_parser("create-user", help="Create a pilot user by hidden password prompt")
    user.add_argument("--tenant-id", required=True)
    user.add_argument("--email", required=True)
    user.add_argument("--role", choices=("member", "admin"), default="member")
    args = parser.parse_args(argv)
    try:
        store = _auth(args.data_dir)
    except (ValueError, OSError) as exc:
        parser.exit(2, f"Not created: {exc}\n")
    try:
        if args.command == "create-tenant":
            if len(args.name.strip()) > 160:
                parser.error("Tenant name must be 160 characters or fewer")
            tenant_id = store.create_tenant(args.name)
            print(json.dumps({"tenant_id": tenant_id, "name": args.name.strip()}))
        else:
            password = getpass.getpass("Pilot password (minimum 12 characters): ")
            if getpass.getpass("Repeat password: ") != password:
                parser.error("Passwords did not match")
            user_id = store.create_user(args.tenant_id, args.email, password, args.role)
            print(json.dumps({"user_id": user_id, "tenant_id": args.tenant_id,
                              "email": args.email.strip().lower(), "role": args.role}))
    except AuthError as exc:
        parser.exit(2, f"Not created: {exc}\n")
    finally:
        store.close()


if __name__ == "__main__":
    main()

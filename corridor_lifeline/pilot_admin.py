"""Pilot tenant/user provisioning and account lifecycle CLI (stdlib only).

Usage:
  python -m corridor_lifeline.pilot_admin --data-dir output/mining create-tenant --name "Operator A"
  python -m corridor_lifeline.pilot_admin --data-dir output/mining create-user \
      --tenant-id ten_... --email user@example.com --role member
  python -m corridor_lifeline.pilot_admin --data-dir output/mining reset-password \
      --tenant-id ten_... --email user@example.com
  python -m corridor_lifeline.pilot_admin --data-dir output/mining disable-user \
      --tenant-id ten_... --email user@example.com
  python -m corridor_lifeline.pilot_admin --data-dir output/mining enable-user \
      --tenant-id ten_... --email user@example.com

Passwords are read from a hidden prompt (never a CLI argument, environment
value, log line or JSON response). Operator account lifecycle commands are
tenant-scoped: a missing email and an email in another tenant both return the
same generic "User not found" error. reset-password/change-password and
disable-user revoke all of that user's sessions; disable-user blocks login
generically until enable-user is run. Accounts created here sign in through
the pilot HTTP namespace `POST /api/pilot/login`.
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


def _new_password():
    password = getpass.getpass("New pilot password (minimum 12 characters): ")
    if getpass.getpass("Repeat new password: ") != password:
        raise ValueError("Passwords did not match")
    return password


def main(argv=None):
    parser = argparse.ArgumentParser(description="Provision and manage AtlasIQ pilot accounts")
    parser.add_argument("--data-dir", default=os.environ.get("ATLASIQ_DATA_DIR", "output/mining"))
    commands = parser.add_subparsers(dest="command", required=True)
    tenant = commands.add_parser("create-tenant", help="Create an isolated pilot tenant")
    tenant.add_argument("--name", required=True)
    user = commands.add_parser("create-user", help="Create a pilot user by hidden password prompt")
    user.add_argument("--tenant-id", required=True)
    user.add_argument("--email", required=True)
    user.add_argument("--role", choices=("member", "admin"), default="member")
    reset = commands.add_parser(
        "reset-password", aliases=["change-password"],
        help="Operator password reset (hidden prompt; revokes all user sessions)")
    reset.add_argument("--tenant-id", required=True)
    reset.add_argument("--email", required=True)
    disable = commands.add_parser(
        "disable-user", help="Disable a pilot user and revoke all their sessions")
    disable.add_argument("--tenant-id", required=True)
    disable.add_argument("--email", required=True)
    enable = commands.add_parser("enable-user", help="Re-enable a disabled pilot user")
    enable.add_argument("--tenant-id", required=True)
    enable.add_argument("--email", required=True)
    args = parser.parse_args(argv)
    creating = args.command in ("create-tenant", "create-user")
    failure_label = "Not created" if creating else "Not changed"
    try:
        store = _auth(args.data_dir)
    except (ValueError, OSError) as exc:
        parser.exit(2, f"{failure_label}: {exc}\n")
    try:
        if args.command == "create-tenant":
            if len(args.name.strip()) > 160:
                parser.error("Tenant name must be 160 characters or fewer")
            tenant_id = store.create_tenant(args.name)
            print(json.dumps({"tenant_id": tenant_id, "name": args.name.strip()}))
        elif args.command == "create-user":
            password = getpass.getpass("Pilot password (minimum 12 characters): ")
            if getpass.getpass("Repeat password: ") != password:
                parser.error("Passwords did not match")
            user_id = store.create_user(args.tenant_id, args.email, password, args.role)
            print(json.dumps({"user_id": user_id, "tenant_id": args.tenant_id,
                              "email": args.email.strip().lower(), "role": args.role}))
        elif args.command in ("reset-password", "change-password"):
            try:
                password = _new_password()
            except ValueError as exc:
                parser.error(str(exc))
            result = store.reset_password(args.tenant_id, args.email, password)
            print(json.dumps(result, sort_keys=True))
        elif args.command == "disable-user":
            result = store.disable_user(args.tenant_id, args.email)
            print(json.dumps(result, sort_keys=True))
        elif args.command == "enable-user":
            result = store.enable_user(args.tenant_id, args.email)
            print(json.dumps(result, sort_keys=True))
    except AuthError as exc:
        parser.exit(2, f"{failure_label}: {exc}\n")
    finally:
        store.close()


if __name__ == "__main__":
    main()

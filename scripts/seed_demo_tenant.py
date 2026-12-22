#!/usr/bin/env python3
"""Seed or reset a clearly-labelled synthetic demo tenant (stdlib only).

This is a local operator/demo utility, not a customer provisioning API:

* ``seed`` is idempotent: it creates (once) the synthetic demo tenant and
  unverified-free admin account, then inserts only missing synthetic example
  readings for two example sites. Re-running it does not duplicate readings
  or rotate an existing demo password.
* ``reset`` removes only the synthetic demo tenant's own readings/sites and
  restores the fixed example seed set. Other tenants, accounts, auth/audit rows
  and unrelated pilot data are never touched. Re-running reset produces the
  same synthetic site/reading state.

Everything written is labelled synthetic: the tenant name, reserved
``example.invalid`` email, ``synthetic-demo-*`` site ids, reading markers
(``synthetic=True``, ``synthetic_label``, ``synthetic_seed_key``), synthetic
actor/source and audit actions. No real customer, operational, contact,
credential or secret data is used. Passwords are read from a hidden prompt or
stdin (never argv/output/logs) and stored only as the existing PBKDF2 hash.

Usage (from the repository root):
    python scripts/seed_demo_tenant.py --data-dir output/mining seed --password-stdin
    python scripts/seed_demo_tenant.py --data-dir output/mining reset --password-stdin
"""
import argparse
import getpass
import json
import os
from pathlib import Path
import sqlite3
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from corridor_lifeline import fuel_ingestion  # noqa: E402
from corridor_lifeline.pilot_data import PilotStore  # noqa: E402
from corridor_lifeline.tenant_auth import (  # noqa: E402
    AuthError, TenantAuthStore, prepare_private_directory,
)

DEMO_TENANT_NAME = (
    "SYNTHETIC DEMO TENANT - AtlasIQ Example Mining Operator (NOT REAL)")
DEMO_ADMIN_EMAIL = "synthetic.demo.admin@example.invalid"
DEMO_ACTOR = "synthetic-demo-seed"
DEMO_SOURCE = "manual"  # audit_record permits manual; payload carries synthetic markers
DEMO_SITE_IDS = ("synthetic-demo-site-alpha", "synthetic-demo-site-beta")
SYNTHETIC_LABEL = (
    "SYNTHETIC DEMO DATA - NOT REAL CUSTOMER OR OPERATIONAL DATA")
SYNTHETIC_SEED_VERSION = "synthetic-demo-seed-v1"
MAX_PASSWORD_BYTES = 4096

# Fixed illustrative timestamps/values so seed and reset are deterministic.
_SYNTHETIC_ROWS = (
    ("alpha-1", {
        "site_id": "synthetic-demo-site-alpha",
        "measured_at": "2026-12-22T06:00:00+00:00",
        "tank_capacity_l": 500000,
        "fuel_level_l": 210000,
        "burn_lph": 4200,
        "reserve_l": 50000,
        "next_delivery_at": "2026-12-23T06:00:00+00:00",
        "next_delivery_l": 120000,
        "delivery_confirmed": False,
    }),
    ("alpha-2", {
        "site_id": "synthetic-demo-site-alpha",
        "measured_at": "2026-12-22T12:00:00+00:00",
        "tank_capacity_l": 500000,
        "fuel_level_l": 185000,
        "burn_lph": 4300,
        "reserve_l": 50000,
        "next_delivery_at": "2026-12-23T06:00:00+00:00",
        "next_delivery_l": 120000,
        "delivery_confirmed": False,
    }),
    ("beta-1", {
        "site_id": "synthetic-demo-site-beta",
        "measured_at": "2026-12-22T07:00:00+00:00",
        "tank_capacity_l": 250000,
        "fuel_level_l": 92000,
        "burn_lph": 3100,
        "reserve_l": 25000,
        "next_delivery_at": "2026-12-23T09:00:00+00:00",
        "next_delivery_l": 60000,
        "delivery_confirmed": False,
    }),
    ("beta-2", {
        "site_id": "synthetic-demo-site-beta",
        "measured_at": "2026-12-22T13:00:00+00:00",
        "tank_capacity_l": 250000,
        "fuel_level_l": 76000,
        "burn_lph": 3150,
        "reserve_l": 25000,
        "next_delivery_at": "2026-12-23T09:00:00+00:00",
        "next_delivery_l": 60000,
        "delivery_confirmed": False,
    }),
)


class DemoSeedError(Exception):
    """Safe demo seed/reset validation or state refusal."""


def synthetic_demo_readings():
    """Return validated deterministic synthetic readings with explicit labels."""
    rows = []
    for suffix, raw in _SYNTHETIC_ROWS:
        validated, errors = fuel_ingestion.validate_reading(dict(raw))
        if errors or validated is None:
            raise DemoSeedError("Synthetic demo reading fixture is invalid")
        validated["synthetic"] = True
        validated["synthetic_label"] = SYNTHETIC_LABEL
        validated["synthetic_seed_version"] = SYNTHETIC_SEED_VERSION
        validated["synthetic_seed_key"] = f"{SYNTHETIC_SEED_VERSION}-{suffix}"
        rows.append(validated)
    return rows


def _validate_password(password):
    if not isinstance(password, str):
        raise DemoSeedError("A password is required to create the synthetic demo admin")
    try:
        encoded = password.encode("utf-8")
    except UnicodeError:
        raise DemoSeedError("Password must be valid UTF-8 text") from None
    if len(password) < 12 or len(encoded) > MAX_PASSWORD_BYTES:
        raise DemoSeedError("Password must be 12 characters or more and at most 4096 bytes")
    return password


def _find_demo_user(auth):
    row = auth._db.execute(
        "SELECT u.id, u.tenant_id, u.email, u.role, u.email_verified,"
        " u.disabled, t.name"
        " FROM users u JOIN tenants t ON t.id=u.tenant_id"
        " WHERE u.email=?", (DEMO_ADMIN_EMAIL,)).fetchone()
    if row is not None and row["name"] != DEMO_TENANT_NAME:
        raise DemoSeedError(
            "The synthetic demo email belongs to a non-demo tenant; refusing to touch it")
    return row


def _ensure_demo_identity(auth, password, *, allow_password_reset=False):
    """Ensure synthetic tenant/admin exist; never touch a non-demo tenant."""
    user = _find_demo_user(auth)
    if user is not None:
        if allow_password_reset and password is not None:
            _validate_password(password)
            auth.reset_password(user["tenant_id"], DEMO_ADMIN_EMAIL, password)
            password_changed = True
        else:
            if password is not None:
                _validate_password(password)
            password_changed = False
        return {"tenant_id": user["tenant_id"], "user_id": user["id"],
                "tenant_created": False, "admin_created": False,
                "password_changed": password_changed}
    if password is None:
        raise DemoSeedError("A password is required to create the synthetic demo admin")
    _validate_password(password)
    tenant = auth._db.execute(
        "SELECT id, name FROM tenants WHERE name=? ORDER BY created_at ASC, id ASC LIMIT 1",
        (DEMO_TENANT_NAME,)).fetchone()
    if tenant is not None:
        tenant_id = tenant["id"]
        tenant_created = False
    else:
        tenant_id = auth.create_tenant(DEMO_TENANT_NAME)
        tenant_created = True
    try:
        user_id = auth.create_user(
            tenant_id, DEMO_ADMIN_EMAIL, password, "admin")
    except AuthError:
        raise DemoSeedError("Could not create the synthetic demo admin") from None
    return {"tenant_id": tenant_id, "user_id": user_id,
            "tenant_created": tenant_created, "admin_created": True,
            "password_changed": False}


def _open_stores(data_dir, auth_iterations):
    directory = prepare_private_directory(Path(data_dir))
    kwargs = {} if auth_iterations is None else {"iterations": int(auth_iterations)}
    auth = TenantAuthStore(str(directory / "auth.sqlite3"), **kwargs)
    try:
        pilot = PilotStore(str(directory / "pilot.sqlite3"))
    except Exception:
        auth.close()
        raise
    return auth, pilot


def _all_readings(pilot, tenant_id):
    items = []
    offset = 0
    while True:
        page = pilot.list_readings(tenant_id, limit=500, offset=offset)
        items.extend(page)
        if len(page) < 500:
            return items
        offset += 500
        if offset >= 100000:
            return items


def _count_demo_readings(pilot, tenant_id):
    readings = _all_readings(pilot, tenant_id)
    return sum(1 for item in readings
               if item.get("synthetic_seed_key", "").startswith(
                   SYNTHETIC_SEED_VERSION + "-"))


def _base_result(action, identity, tenant_id, user_id):
    return {
        "action": action,
        "synthetic": True,
        "synthetic_label": SYNTHETIC_LABEL,
        "tenant_id": tenant_id,
        "tenant_name": DEMO_TENANT_NAME,
        "admin_email": DEMO_ADMIN_EMAIL,
        "admin_user_id": user_id,
        "tenant_created": identity["tenant_created"],
        "admin_created": identity["admin_created"],
        "password_changed": identity["password_changed"],
        "sites": list(DEMO_SITE_IDS),
    }


def seed_demo_tenant(data_dir, *, password=None, auth_iterations=None):
    """Idempotently seed the synthetic demo tenant/sites/readings."""
    auth, pilot = _open_stores(data_dir, auth_iterations)
    try:
        identity = _ensure_demo_identity(auth, password)
        tenant_id = identity["tenant_id"]
        readings = synthetic_demo_readings()
        existing = _all_readings(pilot, tenant_id)
        existing_keys = {item.get("synthetic_seed_key") for item in existing}
        missing = [reading for reading in readings
                   if reading["synthetic_seed_key"] not in existing_keys]
        if missing:
            pilot.insert_readings(
                tenant_id, missing, actor=DEMO_ACTOR, source=DEMO_SOURCE)
            pilot.add_audit(
                tenant_id, DEMO_ACTOR, "synthetic_demo_seeded",
                entity_id="synthetic-demo-tenant",
                detail={"synthetic": True, "synthetic_label": SYNTHETIC_LABEL,
                        "seed_version": SYNTHETIC_SEED_VERSION,
                        "sites": list(DEMO_SITE_IDS),
                        "readings_inserted": len(missing)})
        result = _base_result("seed", identity, tenant_id, identity["user_id"])
        result.update({
            "synthetic_seed_version": SYNTHETIC_SEED_VERSION,
            "synthetic_site_ids": list(DEMO_SITE_IDS),
            "readings_inserted": len(missing),
            "readings_existing": len(readings) - len(missing),
            "readings_total": _count_demo_readings(pilot, tenant_id),
            "notice": "SYNTHETIC DEMO ONLY - not real customer/operational data",
        })
        return result
    finally:
        pilot.close()
        auth.close()


def reset_demo_tenant(data_dir, *, password=None, auth_iterations=None):
    """Reset only the synthetic demo tenant's readings to the fixed seed set."""
    auth, pilot = _open_stores(data_dir, auth_iterations)
    try:
        identity = _ensure_demo_identity(
            auth, password, allow_password_reset=True)
        tenant_id = identity["tenant_id"]
        sites = pilot.list_sites(tenant_id)
        deleted = 0
        for site in sites:
            deleted += pilot.delete_site_readings(
                tenant_id, site["site_id"], actor=DEMO_ACTOR)
        readings = synthetic_demo_readings()
        stored = pilot.insert_readings(
            tenant_id, readings, actor=DEMO_ACTOR, source=DEMO_SOURCE)
        pilot.add_audit(
            tenant_id, DEMO_ACTOR, "synthetic_demo_reset",
            entity_id="synthetic-demo-tenant",
            detail={"synthetic": True, "synthetic_label": SYNTHETIC_LABEL,
                    "seed_version": SYNTHETIC_SEED_VERSION,
                    "sites": list(DEMO_SITE_IDS),
                    "readings_deleted": deleted,
                    "readings_inserted": len(stored)})
        result = _base_result("reset", identity, tenant_id, identity["user_id"])
        result.update({
            "synthetic_seed_version": SYNTHETIC_SEED_VERSION,
            "synthetic_site_ids": list(DEMO_SITE_IDS),
            "readings_deleted": deleted,
            "readings_inserted": len(stored),
            "readings_existing": 0,
            "readings_total": _count_demo_readings(pilot, tenant_id),
            "notice": "SYNTHETIC DEMO ONLY - not real customer/operational data",
        })
        return result
    finally:
        pilot.close()
        auth.close()


def _read_password(args):
    if getattr(args, "password_stdin", False):
        line = sys.stdin.readline()
        if not line:
            raise DemoSeedError("Expected a password on stdin")
        return line.rstrip("\r\n")
    if sys.stdin.isatty() and sys.stderr.isatty():
        return getpass.getpass("Synthetic demo admin password: ")
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Seed/reset clearly-labelled synthetic demo tenant data")
    parser.add_argument(
        "--data-dir", default=os.environ.get("ATLASIQ_DATA_DIR", "output/mining"))
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
            ("seed", "Idempotently seed synthetic tenant/sites/readings"),
            ("reset", "Reset only the synthetic demo tenant to the seed readings")):
        command = commands.add_parser(name, help=help_text)
        command.add_argument(
            "--password-stdin", action="store_true",
            help="Read synthetic demo admin password from stdin (newline-terminated)")
    args = parser.parse_args(argv)
    try:
        password = _read_password(args)
        if args.command == "seed":
            result = seed_demo_tenant(args.data_dir, password=password)
        else:
            result = reset_demo_tenant(args.data_dir, password=password)
    except (DemoSeedError, AuthError, ValueError, OSError, sqlite3.Error) as exc:
        print(f"{args.command} failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

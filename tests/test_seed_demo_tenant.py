"""Synthetic demo tenant seed/reset script tests (stdlib, temp dirs only)."""
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.tenant_auth import (
    AuthError, TenantAuthStore, prepare_private_directory,
)

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "seed_demo_tenant.py"
_spec = importlib.util.spec_from_file_location("seed_demo_tenant", SCRIPT)
seed_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(seed_mod)

PASSWORD = "synthetic-demo-password-01"
NEW_PASSWORD = "synthetic-demo-password-02"


def open_auth(data_dir, iterations=1000):
    return TenantAuthStore(str(Path(data_dir) / "auth.sqlite3"),
                           iterations=iterations)


def open_pilot(data_dir):
    return PilotStore(str(Path(data_dir) / "pilot.sqlite3"))


class SeedDemoTenantTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name) / "private-data"

    def seed(self, **kwargs):
        kwargs.setdefault("password", PASSWORD)
        kwargs.setdefault("auth_iterations", 1000)
        return seed_mod.seed_demo_tenant(self.data_dir, **kwargs)

    def reset(self, **kwargs):
        kwargs.setdefault("auth_iterations", 1000)
        return seed_mod.reset_demo_tenant(self.data_dir, **kwargs)

    def test_synthetic_readings_fixture_is_valid_and_labelled(self):
        readings = seed_mod.synthetic_demo_readings()
        self.assertEqual(len(readings), 4)
        self.assertEqual({row["site_id"] for row in readings},
                         set(seed_mod.DEMO_SITE_IDS))
        for row in readings:
            self.assertTrue(row["synthetic"])
            self.assertEqual(row["synthetic_label"], seed_mod.SYNTHETIC_LABEL)
            self.assertTrue(row["synthetic_label"].startswith("SYNTHETIC"))
            self.assertIn("NOT REAL", row["synthetic_label"])
            self.assertEqual(row["synthetic_seed_version"],
                             seed_mod.SYNTHETIC_SEED_VERSION)
            self.assertTrue(row["synthetic_seed_key"].startswith(
                seed_mod.SYNTHETIC_SEED_VERSION + "-"))
            self.assertIn("runway", row)
            self.assertIn("example", seed_mod.DEMO_ADMIN_EMAIL)
            self.assertTrue(seed_mod.DEMO_ADMIN_EMAIL.endswith(".invalid"))
            self.assertIn("SYNTHETIC", seed_mod.DEMO_TENANT_NAME)
            self.assertIn("NOT REAL", seed_mod.DEMO_TENANT_NAME)

    def test_seed_is_idempotent_and_labelled_synthetic_everywhere(self):
        result = self.seed()
        self.assertEqual(result["action"], "seed")
        self.assertTrue(result["synthetic"])
        self.assertEqual(result["synthetic_label"], seed_mod.SYNTHETIC_LABEL)
        self.assertEqual(result["tenant_name"], seed_mod.DEMO_TENANT_NAME)
        self.assertEqual(result["admin_email"], seed_mod.DEMO_ADMIN_EMAIL)
        self.assertEqual(result["sites"], list(seed_mod.DEMO_SITE_IDS))
        self.assertEqual(result["readings_inserted"], 4)
        self.assertEqual(result["readings_existing"], 0)
        self.assertEqual(result["readings_total"], 4)
        self.assertTrue(result["tenant_created"])
        self.assertTrue(result["admin_created"])
        self.assertFalse(result["password_changed"])
        self.assertIn("SYNTHETIC DEMO ONLY", result["notice"])
        self.assertNotIn(PASSWORD, json.dumps(result))
        self.assertNotIn("pbkdf2", json.dumps(result).lower())
        self.assertEqual(Path(self.data_dir).stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.data_dir / "auth.sqlite3").stat().st_mode & 0o777,
                         0o600)
        self.assertEqual((self.data_dir / "pilot.sqlite3").stat().st_mode & 0o777,
                         0o600)

        auth = open_auth(self.data_dir)
        try:
            row = auth._db.execute(
                "SELECT t.name, u.email, u.role, u.email_verified"
                " FROM users u JOIN tenants t ON t.id=u.tenant_id").fetchone()
            self.assertEqual(row["name"], seed_mod.DEMO_TENANT_NAME)
            self.assertEqual(row["email"], seed_mod.DEMO_ADMIN_EMAIL)
            self.assertEqual(row["role"], "admin")
            self.assertEqual(row["email_verified"], 1)
            token, principal = auth.authenticate(
                seed_mod.DEMO_ADMIN_EMAIL, PASSWORD)
            self.assertEqual(principal["tenant_id"], result["tenant_id"])
            self.assertEqual(principal["role"], "admin")
            self.assertTrue(token)
            self.assertTrue(auth.verify_audit_chain()["ok"])
        finally:
            auth.close()
        raw_auth = (self.data_dir / "auth.sqlite3").read_bytes()
        self.assertNotIn(PASSWORD.encode("utf-8"), raw_auth)

        pilot = open_pilot(self.data_dir)
        try:
            rows = pilot.list_readings(result["tenant_id"])
            self.assertEqual(len(rows), 4)
            self.assertEqual({row["site_id"] for row in rows},
                             set(seed_mod.DEMO_SITE_IDS))
            for row in rows:
                self.assertTrue(row["synthetic"])
                self.assertEqual(row["synthetic_label"],
                                 seed_mod.SYNTHETIC_LABEL)
                self.assertEqual(row["synthetic_seed_version"],
                                 seed_mod.SYNTHETIC_SEED_VERSION)
                self.assertEqual(row["actor"], seed_mod.DEMO_ACTOR)
                self.assertEqual(row["source"], seed_mod.DEMO_SOURCE)
                self.assertIn(row["site_id"], seed_mod.DEMO_SITE_IDS)
            sites = pilot.list_sites(result["tenant_id"])
            self.assertEqual([site["site_id"] for site in sites],
                             sorted(seed_mod.DEMO_SITE_IDS))
            self.assertEqual([site["reading_count"] for site in sites], [2, 2])
            audit = pilot.list_audit(result["tenant_id"])
            actions = [entry["action"] for entry in audit]
            self.assertIn("synthetic_demo_seeded", actions)
            self.assertTrue(all(entry["actor"] == seed_mod.DEMO_ACTOR
                                for entry in audit))
            seeded = [entry for entry in audit
                      if entry["action"] == "synthetic_demo_seeded"][0]
            self.assertTrue(seeded["detail"]["synthetic"])
            self.assertEqual(seeded["detail"]["synthetic_label"],
                             seed_mod.SYNTHETIC_LABEL)
            self.assertTrue(pilot.verify_audit_chain()["ok"])
        finally:
            pilot.close()

        # Idempotent rerun: same identities, counts, no duplicates/audit growth.
        second = self.seed(password=None)
        self.assertEqual(second["tenant_id"], result["tenant_id"])
        self.assertEqual(second["admin_user_id"], result["admin_user_id"])
        self.assertFalse(second["tenant_created"])
        self.assertFalse(second["admin_created"])
        self.assertEqual(second["readings_inserted"], 0)
        self.assertEqual(second["readings_existing"], 4)
        self.assertEqual(second["readings_total"], 4)
        auth = open_auth(self.data_dir)
        try:
            self.assertEqual(auth._db.execute(
                "SELECT COUNT(*) FROM tenants").fetchone()[0], 1)
            self.assertEqual(auth._db.execute(
                "SELECT COUNT(*) FROM users").fetchone()[0], 1)
        finally:
            auth.close()
        pilot = open_pilot(self.data_dir)
        try:
            self.assertEqual(len(pilot.list_readings(result["tenant_id"])), 4)
            self.assertEqual(len(pilot.list_audit(result["tenant_id"])), 5)
        finally:
            pilot.close()

    def test_reset_only_touches_demo_tenant_and_restores_seed(self):
        result = self.seed()
        tenant_id = result["tenant_id"]
        # Add a non-seed demo reading site and a separate foreign tenant.
        pilot = open_pilot(self.data_dir)
        try:
            pilot.insert_readings(tenant_id, [{
                "site_id": "synthetic-demo-site-extra",
                "measured_at": "2026-12-22T14:00:00+00:00",
                "tank_capacity_l": 1000, "fuel_level_l": 500,
                "burn_lph": 10, "reserve_l": 100,
                "next_delivery_at": None, "next_delivery_l": None,
                "delivery_confirmed": False,
            }], actor=seed_mod.DEMO_ACTOR, source="manual")
        finally:
            pilot.close()
        auth = open_auth(self.data_dir)
        try:
            foreign_tenant = auth.create_tenant("Synthetic Foreign Operator")
            auth.create_user(foreign_tenant, "foreign@example.invalid", PASSWORD)
        finally:
            auth.close()
        pilot = open_pilot(self.data_dir)
        try:
            foreign_stored = pilot.insert_readings(foreign_tenant, [{
                "site_id": "foreign-site",
                "measured_at": "2026-12-22T14:00:00+00:00",
                "tank_capacity_l": 1000, "fuel_level_l": 400,
                "burn_lph": 10, "reserve_l": 100,
                "next_delivery_at": None, "next_delivery_l": None,
                "delivery_confirmed": False,
            }], actor="foreign@example.invalid", source="manual")
            foreign_reading_id = foreign_stored[0]["reading"]["id"]
            foreign_audit_before = len(pilot.list_audit(foreign_tenant))
        finally:
            pilot.close()

        reset = self.reset()
        self.assertEqual(reset["action"], "reset")
        self.assertTrue(reset["synthetic"])
        self.assertEqual(reset["tenant_id"], tenant_id)
        self.assertEqual(reset["admin_user_id"], result["admin_user_id"])
        self.assertEqual(reset["readings_deleted"], 5)
        self.assertEqual(reset["readings_inserted"], 4)
        self.assertEqual(reset["readings_existing"], 0)
        self.assertEqual(reset["readings_total"], 4)
        self.assertFalse(reset["password_changed"])
        self.assertFalse(reset["tenant_created"])
        self.assertFalse(reset["admin_created"])
        pilot = open_pilot(self.data_dir)
        try:
            sites = pilot.list_sites(tenant_id)
            self.assertEqual([site["site_id"] for site in sites],
                             sorted(seed_mod.DEMO_SITE_IDS))
            rows = pilot.list_readings(tenant_id)
            self.assertEqual(len(rows), 4)
            self.assertTrue(all(row["synthetic"] for row in rows))
            audit = pilot.list_audit(tenant_id)
            reset_events = [entry for entry in audit
                            if entry["action"] == "synthetic_demo_reset"]
            self.assertTrue(reset_events)
            self.assertTrue(reset_events[0]["detail"]["synthetic"])
            self.assertEqual(reset_events[0]["detail"]["synthetic_label"],
                             seed_mod.SYNTHETIC_LABEL)
            self.assertEqual(reset_events[0]["detail"]["readings_inserted"], 4)
            # Foreign tenant data is untouched.
            self.assertEqual([s["site_id"] for s in pilot.list_sites(foreign_tenant)],
                             ["foreign-site"])
            self.assertEqual(pilot.get_reading(foreign_reading_id)["site_id"],
                             "foreign-site")
            self.assertEqual(len(pilot.list_audit(foreign_tenant)),
                             foreign_audit_before)
            self.assertTrue(pilot.verify_audit_chain()["ok"])
        finally:
            pilot.close()
        # Repeated reset is stable and demo password still works.
        again = self.reset()
        self.assertEqual(again["readings_deleted"], 4)
        self.assertEqual(again["readings_inserted"], 4)
        self.assertEqual(again["readings_total"], 4)
        auth = open_auth(self.data_dir)
        try:
            self.assertTrue(auth.authenticate(
                seed_mod.DEMO_ADMIN_EMAIL, PASSWORD)[0])
            self.assertEqual(auth._db.execute(
                "SELECT COUNT(*) FROM users").fetchone()[0], 2)
            self.assertTrue(auth.verify_audit_chain()["ok"])
        finally:
            auth.close()

    def test_reset_password_and_safety_refusals(self):
        result = self.seed()
        reset = self.reset(password=NEW_PASSWORD)
        self.assertTrue(reset["password_changed"])
        self.assertNotIn(NEW_PASSWORD, json.dumps(reset))
        auth = open_auth(self.data_dir)
        try:
            with self.assertRaises(AuthError):
                auth.authenticate(seed_mod.DEMO_ADMIN_EMAIL, PASSWORD)
            self.assertTrue(auth.authenticate(
                seed_mod.DEMO_ADMIN_EMAIL, NEW_PASSWORD)[0])
        finally:
            auth.close()
        raw_auth = (self.data_dir / "auth.sqlite3").read_bytes()
        self.assertNotIn(NEW_PASSWORD.encode("utf-8"), raw_auth)

        # Weak password and missing password for a new seed are refused safely.
        with tempfile.TemporaryDirectory() as other_tmp:
            other_dir = Path(other_tmp) / "data"
            with self.assertRaises(seed_mod.DemoSeedError):
                seed_mod.seed_demo_tenant(
                    other_dir, password="short", auth_iterations=1000)
            with self.assertRaises(seed_mod.DemoSeedError):
                seed_mod.seed_demo_tenant(
                    other_dir, password=None, auth_iterations=1000)

        # A non-demo tenant already using the reserved demo email is never touched.
        with tempfile.TemporaryDirectory() as other_tmp:
            other_dir = Path(other_tmp) / "data"
            prepare_private_directory(other_dir)
            store = TenantAuthStore(
                str(other_dir / "auth.sqlite3"), iterations=1000)
            try:
                real_tenant = store.create_tenant("Synthetic Non-Demo Customer")
                real_user = store.create_user(
                    real_tenant, seed_mod.DEMO_ADMIN_EMAIL, "non-demo-password-1")
            finally:
                store.close()
            with self.assertRaises(seed_mod.DemoSeedError) as refused:
                seed_mod.seed_demo_tenant(
                    other_dir, password=PASSWORD, auth_iterations=1000)
            self.assertIn("refusing to touch it", str(refused.exception))
            store = TenantAuthStore(
                str(other_dir / "auth.sqlite3"), iterations=1000)
            try:
                user = store._db.execute(
                    "SELECT id, tenant_id FROM users WHERE email=?",
                    (seed_mod.DEMO_ADMIN_EMAIL,)).fetchone()
                self.assertEqual(user["tenant_id"], real_tenant)
                self.assertEqual(user["id"], real_user)
                self.assertEqual(store._db.execute(
                    "SELECT COUNT(*) FROM tenants").fetchone()[0], 1)
            finally:
                store.close()
            self.assertEqual(result["admin_email"], seed_mod.DEMO_ADMIN_EMAIL)

    def test_cli_seed_idempotent_reset_and_no_password_output(self):
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        cmd = [sys.executable, str(SCRIPT), "--data-dir", str(self.data_dir)]
        seeded = subprocess.run(
            cmd + ["seed", "--password-stdin"], input=PASSWORD + "\n",
            text=True, capture_output=True, cwd=str(ROOT), env=env, timeout=120)
        self.assertEqual(seeded.returncode, 0, seeded.stderr)
        self.assertNotIn(PASSWORD, seeded.stdout)
        self.assertNotIn(PASSWORD, seeded.stderr)
        payload = json.loads(seeded.stdout)
        self.assertTrue(payload["synthetic"])
        self.assertEqual(payload["readings_inserted"], 4)
        self.assertNotIn("code", payload)

        again = subprocess.run(
            cmd + ["seed"], stdin=subprocess.DEVNULL, text=True,
            capture_output=True, cwd=str(ROOT), env=env, timeout=120)
        self.assertEqual(again.returncode, 0, again.stderr)
        again_payload = json.loads(again.stdout)
        self.assertEqual(again_payload["tenant_id"], payload["tenant_id"])
        self.assertEqual(again_payload["readings_inserted"], 0)
        self.assertEqual(again_payload["readings_total"], 4)

        reset = subprocess.run(
            cmd + ["reset", "--password-stdin"],
            input=NEW_PASSWORD + "\n", text=True, capture_output=True,
            cwd=str(ROOT), env=env, timeout=120)
        self.assertEqual(reset.returncode, 0, reset.stderr)
        self.assertNotIn(NEW_PASSWORD, reset.stdout)
        self.assertNotIn(NEW_PASSWORD, reset.stderr)
        reset_payload = json.loads(reset.stdout)
        self.assertTrue(reset_payload["password_changed"])
        self.assertEqual(reset_payload["readings_deleted"], 4)
        self.assertEqual(reset_payload["readings_inserted"], 4)
        auth = TenantAuthStore(str(self.data_dir / "auth.sqlite3"))
        try:
            self.assertTrue(auth.authenticate(
                seed_mod.DEMO_ADMIN_EMAIL, NEW_PASSWORD)[0])
        finally:
            auth.close()

        bad = subprocess.run(
            cmd + ["seed", "--password-stdin"], input="short\n", text=True,
            capture_output=True, cwd=str(ROOT), env=env, timeout=120)
        self.assertNotEqual(bad.returncode, 0)
        self.assertNotIn("short", bad.stdout)
        self.assertEqual(bad.stdout, "")


if __name__ == "__main__":
    unittest.main()

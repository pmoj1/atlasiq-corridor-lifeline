"""A479 pilot audit-trail integrity gate proof.

PILOT-GATE work, not another registry. Audit first across core audit stores:
- ``tenant_audit.py`` (``TenantAuditLog``): append-only ``tenant_audit_log``
  rows with SQLite no-update/no-delete triggers, hash chain
  (``audit_entry_hash``/``verify_chain_rows``), injected ``now`` clock,
  tenant-scoped ``query`` and secret-key/text redaction.
- ``tenant_auth.py`` (``TenantAuthStore``): append-only hash-chained
  ``auth_audit`` rows written by public tenant/user/login/lifecycle/access
  methods, injected ``now`` clock, tenant-scoped ``audit_for_tenant`` and
  ``verify_audit_chain``.
- ``pilot_data.py`` (``PilotStore``): append-only hash-chained ``pilot_audit``
  rows appended by public reading import, deletion and ``add_audit`` methods,
  tenant-scoped ``list_audit`` and ``verify_audit_chain``; HTTP
  ``GET /api/pilot/audit`` exposes own-tenant ``items`` + bounded own
  ``auth_entries`` and appends no rows.
- ``tests/test_tenant_audit_log.py`` (A293), ``tests/test_pilot_audit_
  integrity.py`` (A331), ``test_pilot_audit_chain_tamper.py`` (A56),
  ``test_pilot_audit_export_isolation.py`` (A179) and ``test_pilot_audit_
  immutability.py`` (A190) already cover per-store pieces; this gate adds one
  focused proof over public APIs for append-only preservation, tenant
  isolation, deterministic injected-clock order/timestamps and secret/PII-free
  audit payloads.

Two real public-API audit payload gaps were proven failing-first and fixed
with the smallest backend changes in the implicated audit modules:
1. ``tenant_audit.py`` sanitized secret keys/text but stored synthetic
   email/phone/URL PII in ``TenantAuditLog.append`` detail unchecked; PII
   patterns/keys are now redacted with ``[REDACTED]``.
2. ``pilot_data.py`` ``PilotStore.add_audit`` stored arbitrary detail verbatim
   (including synthetic token/password/email/phone/URL); it now reuses
   ``tenant_audit.sanitize_audit_detail`` before persistence.
Authenticated actor identity/email remains intentionally stored in the actor
column as part of the audit identity contract; synthetic sentinel secrets and
PII supplied in payload/detail fields must not appear in audit histories.

Synthetic loopback/temp SQLite/in-memory only; no frontend/UI/styles/templates,
deployment, secrets, provider calls, package installs or buyer contact.
**NOT YET READY FOR PILOTS** retained.
"""
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.tenant_audit import (
    REDACTED as TENANT_REDACTED,
    TenantAuditLog,
)
from corridor_lifeline.tenant_auth import (
    AUDIT_GENESIS,
    AuthError,
    TenantAuthStore,
    audit_entry_hash,
)

BASE_DT = datetime(2027, 1, 15, 8, 0, 0, tzinfo=timezone.utc)
BASE_EPOCH = 1_800_000_000.0
BASE_ISO = BASE_DT.isoformat(timespec="microseconds")
TOKEN = "z" * 32
TENANT_A = "synthetic-a479-tenant-a"
TENANT_B = "synthetic-a479-tenant-b"
ACTOR_LABEL = "synthetic-a479-operator"
PASSWORD_SENTINEL = "Synthetic-A479-Password-Secret-9f3a"
TOKEN_SENTINEL = "Synthetic-A479-Token-Secret-8e2b"
PII_EMAIL = "sentinel.a479.person@example.invalid"
PII_PHONE = "+61 400 479 479"
PII_URL = "https://example.invalid/a479-private"
UNKNOWN_EMAIL = "unknown.sentinel.a479@example.invalid"
ADMIN_A_EMAIL = "a479-admin-alpha@example.invalid"
ADMIN_B_EMAIL = "a479-admin-bravo@example.invalid"
ADMIN_A_PASSWORD = "Synthetic-A479-Alpha-Password-1"
ADMIN_B_PASSWORD = "Synthetic-A479-Bravo-Password-2"
SENTINEL_MARKERS = (
    PASSWORD_SENTINEL, TOKEN_SENTINEL, PII_EMAIL, PII_PHONE, PII_URL,
    UNKNOWN_EMAIL + "_RAW_PAYLOAD_SENTINEL", "SENTINEL-CONFIRM-A479",
)
STACK_MARKERS = ("Traceback", "File \"", "sqlite3", "OperationalError", "RuntimeError")


def finite_json(value):
    text = json.dumps(value, allow_nan=False, ensure_ascii=False)
    if "NaN" in text or "Infinity" in text:
        raise AssertionError("non-finite JSON value leaked")


class SequenceClock:
    def __init__(self, start=BASE_DT):
        self.start = start
        self.calls = 0

    def __call__(self):
        value = self.start + timedelta(seconds=self.calls)
        self.calls += 1
        return value


def reading_for(site_id, *, level=185000):
    return {
        "site_id": site_id,
        "measured_at": "2024-01-01T06:00:00+00:00",
        "tank_capacity_l": 500000,
        "fuel_level_l": level,
        "burn_lph": 4200,
        "reserve_l": 50000,
        "delivery_confirmed": False,
    }


class TenantAuditLogGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "audit.sqlite3"
        self.clock = SequenceClock()
        self.audit = TenantAuditLog(self.path, now=self.clock)
        self.addCleanup(self.audit.close)

    def assert_no_sentinel(self, value):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        for marker in SENTINEL_MARKERS + STACK_MARKERS:
            self.assertNotIn(marker, text)
        finite_json(value) if not isinstance(value, str) else None

    def test_append_only_order_clock_isolation_and_secret_pii_redaction(self):
        detail = {
            "safe": "kept-safe-value",
            "count": 2,
            "password": PASSWORD_SENTINEL,
            "token": TOKEN_SENTINEL,
            "email": PII_EMAIL,
            "phone": PII_PHONE,
            "contact": PII_URL,
            "note": f"email={PII_EMAIL}; phone {PII_PHONE}; {PII_URL}",
            "nested": {"safe_nested": "kept-nested", "email": PII_EMAIL},
        }
        first = self.audit.record_login_success(
            TENANT_A, ACTOR_LABEL, entity_id="entity-a1", detail=detail)
        second = self.audit.record_login_failure(
            TENANT_A, ACTOR_LABEL, entity_id="entity-a2",
            detail={"reason": "credentials_rejected", "email": PII_EMAIL})
        third = self.audit.record_data_import(
            TENANT_B, ACTOR_LABEL, entity_id="entity-b1", source="csv",
            row_count=1, detail={"site_id": "safe-b", "note": PII_PHONE})
        self.assertEqual(first["detail"]["safe"], "kept-safe-value")
        self.assertEqual(first["detail"]["count"], 2)
        self.assertEqual(first["detail"]["password"], TENANT_REDACTED)
        self.assertEqual(first["detail"]["token"], TENANT_REDACTED)
        self.assertEqual(first["detail"]["email"], TENANT_REDACTED)
        self.assertEqual(first["detail"]["phone"], TENANT_REDACTED)
        self.assertEqual(first["detail"]["contact"], TENANT_REDACTED)
        self.assertEqual(first["detail"]["note"], TENANT_REDACTED)
        self.assertEqual(first["detail"]["nested"], {
            "safe_nested": "kept-nested", "email": TENANT_REDACTED})
        self.assertEqual(second["detail"]["email"], TENANT_REDACTED)
        self.assertEqual(second["detail"]["reason"], "credentials_rejected")
        self.assertEqual(third["detail"]["note"], TENANT_REDACTED)
        self.assertEqual(first["at"], BASE_ISO)
        self.assertEqual(second["at"],
                         (BASE_DT + timedelta(seconds=1)).isoformat(
                             timespec="microseconds"))
        self.assertEqual(third["at"],
                         (BASE_DT + timedelta(seconds=2)).isoformat(
                             timespec="microseconds"))
        self.assertEqual([first["id"], second["id"], third["id"]], [1, 2, 3])

        rows_a = self.audit.query(TENANT_A, limit=500)
        rows_b = self.audit.query(TENANT_B, limit=500)
        self.assertEqual([row["id"] for row in rows_a], [2, 1])
        self.assertEqual([row["id"] for row in rows_b], [3])
        self.assertTrue(all(row["tenant_id"] == TENANT_A for row in rows_a))
        self.assertTrue(all(row["tenant_id"] == TENANT_B for row in rows_b))
        for row in rows_a + rows_b:
            self.assert_no_sentinel(row)
        self.assert_no_sentinel(self.audit.query(TENANT_A, limit=500))
        # PII/secrets never reach raw rows or the private SQLite file bytes.
        raw_rows = [tuple(row) for row in self.audit._db.execute(
            "SELECT * FROM tenant_audit_log ORDER BY id")]
        self.assert_no_sentinel(raw_rows)
        self.assert_no_sentinel(self.path.read_bytes().decode("latin-1"))
        self.assert_no_sentinel([tuple(row) for row in self.audit._db.execute(
            "SELECT detail FROM tenant_audit_log ORDER BY id")])
        # Returned rows are copies; read-only queries append no rows.
        copy_rows = copy.deepcopy(rows_a)
        copy_rows[0]["detail"]["safe"] = "client-copy-tamper"
        copy_rows[0]["action"] = "forged"
        self.assertEqual(self.audit.query(TENANT_A, limit=500), rows_a)
        self.assertEqual(self.audit.verify_chain(), {
            "ok": True, "checked": 3, "broken_at": None, "reason": None})

        # Later appends preserve prior rows/ids/order; tenant B does not alter A.
        before_a = self.audit.query(TENANT_A, limit=500)
        fourth = self.audit.record_admin_action(
            TENANT_A, ACTOR_LABEL, "a479_followup", entity_id="entity-a3",
            detail={"safe": "followup"})
        after_a = self.audit.query(TENANT_A, limit=500)
        self.assertEqual(after_a[0]["id"], fourth["id"])
        self.assertEqual(after_a[1:], before_a)
        self.assertEqual(self.audit.query(TENANT_B, limit=500), rows_b)
        self.assert_no_sentinel(after_a)
        self.assertEqual(self.audit.verify_chain(), {
            "ok": True, "checked": 4, "broken_at": None, "reason": None})

        # Raw UPDATE/DELETE are refused by append-only SQLite triggers.
        with self.assertRaises(sqlite3.DatabaseError):
            self.audit._db.execute(
                "UPDATE tenant_audit_log SET detail=? WHERE id=1",
                (json.dumps({"tampered": PASSWORD_SENTINEL}),))
        self.audit._db.rollback()
        with self.assertRaises(sqlite3.DatabaseError):
            self.audit._db.execute("DELETE FROM tenant_audit_log WHERE id=1")
        self.audit._db.rollback()
        self.assertEqual(self.audit.query(TENANT_A, limit=500), after_a)
        self.assertEqual(self.audit.verify_chain()["ok"], True)


class PilotStoreAuditGateTests(unittest.TestCase):
    def test_add_audit_sanitizes_and_public_methods_append_only_isolated(self):
        store = PilotStore(":memory:")
        self.addCleanup(store.close)
        safe_detail = {
            "safe": "visible-safe-value",
            "count": 2,
            "password": PASSWORD_SENTINEL,
            "token": TOKEN_SENTINEL,
            "email": PII_EMAIL,
            "phone": PII_PHONE,
            "contact": PII_URL,
            "note": f"password={PASSWORD_SENTINEL}; {PII_EMAIL}",
            "nested": {"safe_nested": "nested-safe", "token": TOKEN_SENTINEL},
        }
        entry = store.add_audit(
            TENANT_A, ACTOR_LABEL, "synthetic_action", entity_id="e-1",
            detail=safe_detail)
        self.assertEqual(entry["detail"]["safe"], "visible-safe-value")
        self.assertEqual(entry["detail"]["count"], 2)
        for key in ("password", "token", "email", "phone", "contact"):
            self.assertEqual(entry["detail"][key], "[REDACTED]", key)
        self.assertEqual(entry["detail"]["note"], "[REDACTED]")
        self.assertEqual(entry["detail"]["nested"], {
            "safe_nested": "nested-safe", "token": "[REDACTED]"})
        listed = store.list_audit(TENANT_A, limit=500)
        self.assertEqual(listed[0]["id"], entry["id"])
        self.assertEqual(listed[0]["detail"], entry["detail"])
        raw = [tuple(row) for row in store._db.execute(
            "SELECT * FROM pilot_audit ORDER BY id")]
        blob = json.dumps(raw, default=str)
        for marker in SENTINEL_MARKERS + STACK_MARKERS:
            self.assertNotIn(marker, blob)
        self.assertEqual(store.list_audit(TENANT_B, limit=500), [])

        # Public reading insert/delete appends rows and preserves prior events.
        before = copy.deepcopy(store.list_audit(TENANT_A, limit=500))
        stored_a = store.insert_readings(
            TENANT_A, [reading_for("synthetic-a479-site-a")],
            actor=ACTOR_LABEL, source="manual")
        self.assertEqual(len(stored_a), 1)
        self.assertEqual(stored_a[0]["reading"]["site_id"],
                         "synthetic-a479-site-a")
        after_insert = store.list_audit(TENANT_A, limit=500)
        self.assertEqual(after_insert[1:], before)
        self.assertEqual([row["id"] for row in after_insert],
                         sorted((row["id"] for row in after_insert),
                                reverse=True))
        self.assertTrue(all(row["tenant_id"] == TENANT_A
                            for row in after_insert))
        deleted = store.delete_site_readings(
            TENANT_A, "synthetic-a479-site-a", actor=ACTOR_LABEL)
        self.assertEqual(deleted, 1)
        after_delete = store.list_audit(TENANT_A, limit=500)
        self.assertEqual(after_delete[0]["action"], "data_deletion")
        self.assertEqual(after_delete[1], after_insert[0])
        self.assertEqual(after_delete[2:], before)
        self.assertEqual(store.list_audit(TENANT_B, limit=500), [])
        self.assertEqual(store.verify_audit_chain(), {
            "ok": True, "checked": 3, "broken_at": None, "reason": None})
        # Second delete of empty site appends nothing and preserves history.
        self.assertEqual(store.delete_site_readings(
            TENANT_A, "synthetic-a479-site-a", actor=ACTOR_LABEL), 0)
        self.assertEqual(store.list_audit(TENANT_A, limit=500), after_delete)
        # Another tenant's events never appear in A history and vice versa.
        store.insert_readings(
            TENANT_B, [reading_for("synthetic-a479-site-b")],
            actor=ACTOR_LABEL, source="manual")
        self.assertEqual(store.list_audit(TENANT_A, limit=500), after_delete)
        b_rows = store.list_audit(TENANT_B, limit=500)
        self.assertTrue(all(row["tenant_id"] == TENANT_B for row in b_rows))
        self.assertNotIn("synthetic-a479-site-b", json.dumps(after_delete))
        self.assertNotIn("synthetic-a479-site-a", json.dumps(b_rows))
        for marker in SENTINEL_MARKERS + STACK_MARKERS:
            self.assertNotIn(marker, json.dumps(
                after_delete + b_rows, sort_keys=True))


class TenantAuthAuditGateTests(unittest.TestCase):
    def test_auth_audit_append_only_clock_order_isolation_no_sentinel(self):
        clock_value = [BASE_EPOCH]
        auth = TenantAuthStore(":memory:", iterations=1000,
                               now=lambda: clock_value[0])
        self.addCleanup(auth.close)
        tenant_a = auth.create_tenant("Synthetic A479 Alpha")
        tenant_b = auth.create_tenant("Synthetic A479 Bravo")
        user_a = auth.create_user(tenant_a, ADMIN_A_EMAIL,
                                   ADMIN_A_PASSWORD, "admin")
        user_b = auth.create_user(tenant_b, ADMIN_B_EMAIL,
                                   ADMIN_B_PASSWORD, "member")
        token_a, principal_a = auth.authenticate(ADMIN_A_EMAIL,
                                                 ADMIN_A_PASSWORD)
        self.assertEqual(principal_a["tenant_id"], tenant_a)
        baseline_a = auth.audit_for_tenant(tenant_a, 500)
        baseline_b = auth.audit_for_tenant(tenant_b, 500)
        self.assertTrue(baseline_a)
        self.assertTrue(baseline_b)
        self.assertTrue(all(row["tenant_id"] == tenant_a
                            for row in baseline_a))
        self.assertTrue(all(row["tenant_id"] == tenant_b
                            for row in baseline_b))
        self.assertTrue(all(row["at"] == BASE_EPOCH for row in baseline_a))
        self.assertTrue(all(row["at"] == BASE_EPOCH for row in baseline_b))
        self.assertEqual([row["event"] for row in baseline_a],
                         ["login_succeeded", "user_created", "tenant_created"])
        # Returned auth audit rows are copies; querying appends no rows.
        copy_rows = copy.deepcopy(baseline_a)
        copy_rows[0]["event"] = "forged"
        copy_rows[0]["detail"] = "forged"
        self.assertEqual(auth.audit_for_tenant(tenant_a, 500), baseline_a)
        self.assertEqual(auth.verify_audit_chain(), {
            "ok": True, "checked": 5, "broken_at": None, "reason": None})

        # Later own/foreign operations append only; prior rows unchanged.
        for _ in range(2):
            with self.assertRaises(AuthError):
                auth.authenticate(ADMIN_A_EMAIL, PASSWORD_SENTINEL)
        with self.assertRaises(AuthError):
            auth.authenticate(UNKNOWN_EMAIL, PASSWORD_SENTINEL)
        reset = auth.reset_password(tenant_a, ADMIN_A_EMAIL,
                                    "Synthetic-A479-New-Password-3")
        self.assertEqual(reset["status"], "password_reset")
        auth.disable_user(tenant_a, ADMIN_A_EMAIL)
        auth.enable_user(tenant_a, ADMIN_A_EMAIL)
        with self.assertRaises(AuthError):
            auth.require_tenant(principal_a, tenant_b)
        auth.revoke_session(token_a)
        token_b, _principal_b = auth.authenticate(ADMIN_B_EMAIL,
                                                  ADMIN_B_PASSWORD)
        self.assertTrue(token_b)
        after_a = auth.audit_for_tenant(tenant_a, 500)
        after_b = auth.audit_for_tenant(tenant_b, 500)
        self.assertEqual(after_a[-len(baseline_a):], baseline_a)
        self.assertEqual(after_b[-len(baseline_b):], baseline_b)
        self.assertTrue(all(row["tenant_id"] == tenant_a
                            for row in after_a))
        self.assertTrue(all(row["tenant_id"] == tenant_b
                            for row in after_b))
        self.assertTrue(all(row["at"] == BASE_EPOCH
                            for row in after_a + after_b))
        # Re-authenticating after reset works; lifecycle events preserved.
        token_a2, _principal_a2 = auth.authenticate(
            ADMIN_A_EMAIL, "Synthetic-A479-New-Password-3")
        self.assertTrue(token_a2)
        final_a = auth.audit_for_tenant(tenant_a, 500)
        self.assertEqual(final_a[-len(after_a):], after_a)
        self.assertEqual(
            [row["event"] for row in final_a[:8]],
            ["login_succeeded", "tenant_access_denied", "user_enabled",
             "user_disabled", "password_reset", "login_failed",
             "login_failed", "login_succeeded"])
        self.assertEqual(auth.verify_audit_chain()["ok"], True)
        # Raw auth_audit table stores no password/email/PII/secret sentinels.
        raw_rows = [tuple(row) for row in auth._db.execute(
            "SELECT at,event,user_id,tenant_id,detail FROM auth_audit"
            " ORDER BY id")]
        blob = json.dumps(raw_rows, default=str)
        for marker in SENTINEL_MARKERS + STACK_MARKERS:
            self.assertNotIn(marker, blob)
        self.assertNotIn(ADMIN_A_EMAIL, blob)
        self.assertNotIn(ADMIN_B_EMAIL, blob)
        # Auth chain tamper is detected with fixed result fields, no sentinel.
        with auth._lock:
            # Simulate a stronger raw writer bypassing the A581 append-only
            # trigger; the auth audit hash chain must still detect tampering.
            auth._db.execute('DROP TRIGGER IF EXISTS trg_auth_audit_no_update')
            auth._db.execute(
                "UPDATE auth_audit SET detail=? WHERE id=2",
                ("password=" + PASSWORD_SENTINEL,))
            auth._db.commit()
        broken = auth.verify_audit_chain()
        self.assertEqual(set(broken),
                         {"ok", "checked", "broken_at", "reason"})
        self.assertFalse(broken["ok"])
        for marker in SENTINEL_MARKERS + STACK_MARKERS:
            self.assertNotIn(marker, json.dumps(broken))


class HTTPAuditTrailGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.service.auth._now = lambda: BASE_EPOCH
        self.service.tenant_audit._now = lambda: BASE_DT
        self.server = ThreadingHTTPServer(("127.0.0.1", 0),
                                          self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()

        def stop():
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=5)

        self.addCleanup(stop)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.tenant_a = self.service.auth.create_tenant("Synthetic A479 Alpha")
        self.tenant_b = self.service.auth.create_tenant("Synthetic A479 Bravo")
        self.service.auth.create_user(
            self.tenant_a, ADMIN_A_EMAIL, ADMIN_A_PASSWORD, "admin")
        self.service.auth.create_user(
            self.tenant_b, ADMIN_B_EMAIL, ADMIN_B_PASSWORD, "admin")
        self.cookie_a = self.login(ADMIN_A_EMAIL, ADMIN_A_PASSWORD)
        self.cookie_b = self.login(ADMIN_B_EMAIL, ADMIN_B_PASSWORD)

    def request(self, method, path, *, body=None, raw=None, cookie=""):
        headers = {"Origin": self.base, "X-AtlasIQ-Token": self.service.csrf}
        if cookie:
            headers["Cookie"] = cookie
        data = None
        if raw is not None:
            data = raw.encode("utf-8") if isinstance(raw, str) else raw
            headers["Content-Type"] = "text/csv; charset=utf-8"
        elif body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif method in ("POST", "DELETE"):
            data = b""
        req = Request(self.base + path, data=data, headers=headers,
                      method=method)
        try:
            resp = urlopen(req, timeout=10)
        except HTTPError as exc:
            resp = exc
        response_raw = resp.read()
        content_type = resp.headers.get("Content-Type") or ""
        payload = (json.loads(response_raw.decode("utf-8"))
                   if response_raw and "json" in content_type
                   else response_raw)
        return resp.status, payload, resp.headers, response_raw

    def login(self, email, password):
        status, payload, headers, _raw = self.request(
            "POST", "/api/pilot/login",
            body={"email": email, "password": password})
        self.assertEqual(status, 200, payload)
        return headers["Set-Cookie"].split(";", 1)[0]

    def snapshot_tables(self):
        tables = {}
        for name, conn, key in (
                ("pilot_audit", self.service.pilot_store._db, "id"),
                ("auth_audit", self.service.auth._db, "id"),
                ("tenant_audit_log", self.service.tenant_audit._db, "id")):
            with sqlite3.connect(":memory:") as _:
                pass
            rows = conn.execute(
                f"SELECT * FROM {name} ORDER BY {key}").fetchall()
            tables[name] = [tuple(row) for row in rows]
        return tables

    def audit_get(self, cookie, query="?limit=500"):
        status, payload, headers, raw = self.request(
            "GET", "/api/pilot/audit" + query, cookie=cookie)
        self.assertEqual(status, 200, payload)
        self.assertNotIn("Set-Cookie", headers)
        return payload, raw.decode("utf-8")

    def test_http_audit_append_only_isolation_clock_and_no_sentinel(self):
        # Create pilot/tenant/auth audit events for both tenants, including
        # rejected inputs carrying synthetic secret/PII sentinels.
        status, _p, _h, _raw = self.request(
            "POST", "/api/pilot/readings",
            body=reading_for("synthetic-a479-site-a"), cookie=self.cookie_a)
        self.assertEqual(status, 201)
        status, _p, _h, _raw = self.request(
            "POST", "/api/pilot/readings",
            body={"site_id": UNKNOWN_EMAIL,
                  "measured_at": "2024-01-01T06:00:00+00:00",
                  "tank_capacity_l": 500000, "fuel_level_l": 185000,
                  "burn_lph": -1, "reserve_l": 50000},
            cookie=self.cookie_a)
        self.assertEqual(status, 422)
        header = ",".join((
            "site_id", "measured_at", "tank_capacity_l", "fuel_level_l",
            "burn_lph", "reserve_l", "next_delivery_at", "next_delivery_l",
            "delivery_confirmed"))
        bad_csv = header + "\n" + ",".join((
            PII_EMAIL, "2024-01-01T06:00:00+00:00", "500000", "185000", "0",
            "50000", "", "", "")) + "\n"
        status, _p, _h, _raw = self.request(
            "POST", "/api/pilot/readings/import", raw=bad_csv,
            cookie=self.cookie_a)
        self.assertEqual(status, 422)
        status, _p, _h, _raw = self.request(
            "DELETE", "/api/pilot/sites/synthetic-a479-site-a/readings",
            body={"confirm": "SENTINEL-CONFIRM-A479"},
            cookie=self.cookie_a)
        self.assertEqual(status, 422)
        status, _p, _h, _raw = self.request(
            "DELETE", "/api/pilot/sites/synthetic-a479-site-a/readings",
            body={"confirm": "synthetic-a479-site-a"},
            cookie=self.cookie_a)
        self.assertEqual(status, 200)
        status, _p, _h, _raw = self.request(
            "POST", "/api/pilot/login",
            body={"email": UNKNOWN_EMAIL, "password": PASSWORD_SENTINEL})
        self.assertEqual(status, 401)
        status, _p, _h, _raw = self.request(
            "POST", "/api/pilot/readings",
            body=reading_for("synthetic-a479-site-b", level=195000),
            cookie=self.cookie_b)
        self.assertEqual(status, 201)

        before = self.snapshot_tables()
        payload_a1, raw_a1 = self.audit_get(self.cookie_a)
        payload_a2, raw_a2 = self.audit_get(self.cookie_a)
        payload_b, raw_b = self.audit_get(self.cookie_b)
        self.assertEqual(payload_a1, payload_a2)
        self.assertEqual(raw_a1, raw_a2)
        self.assertEqual(self.snapshot_tables(), before)

        # Tenant A sees only own pilot events and own auth history; tenant B
        # sees only own events. Ordering is newest-first ids; injected clocks
        # give deterministic auth/tenant-audit timestamps.
        self.assertTrue(payload_a1["items"])
        self.assertTrue(all(item["tenant_id"] == self.tenant_a
                            for item in payload_a1["items"]))
        self.assertEqual(
            [item["id"] for item in payload_a1["items"]],
            sorted((item["id"] for item in payload_a1["items"]),
                   reverse=True))
        self.assertEqual(
            [item["action"] for item in payload_a1["items"]],
            ["data_deletion", "data_deletion_rejected",
             "csv_import_rejected", "reading_rejected", "reading_manual"])
        self.assertEqual(payload_a1["auth_entries"],
                         self.service.auth.audit_for_tenant(
                             self.tenant_a, 100))
        self.assertTrue(all(entry["tenant_id"] == self.tenant_a
                            for entry in payload_a1["auth_entries"]))
        self.assertTrue(all(entry["at"] == BASE_EPOCH
                            for entry in payload_a1["auth_entries"]))
        self.assertTrue(payload_b["items"])
        self.assertTrue(all(item["tenant_id"] == self.tenant_b
                            for item in payload_b["items"]))
        self.assertEqual([item["action"] for item in payload_b["items"]],
                         ["reading_manual"])
        self.assertTrue(all(entry["tenant_id"] == self.tenant_b
                            for entry in payload_b["auth_entries"]))
        for text in (json.dumps(payload_a1, sort_keys=True),
                     json.dumps(payload_b, sort_keys=True), raw_a1, raw_b):
            for marker in SENTINEL_MARKERS + STACK_MARKERS:
                self.assertNotIn(marker, text)
        for marker in (ADMIN_B_EMAIL, "synthetic-a479-site-b", self.tenant_b):
            self.assertNotIn(marker, raw_a1)
        for marker in (ADMIN_A_EMAIL, "synthetic-a479-site-a", self.tenant_a):
            self.assertNotIn(marker, raw_b)
        tenant_audit_a = self.service.tenant_audit.query(
            self.tenant_a, limit=500)
        tenant_audit_b = self.service.tenant_audit.query(
            self.tenant_b, limit=500)
        self.assertTrue(tenant_audit_a)
        self.assertTrue(tenant_audit_b)
        self.assertTrue(all(row["tenant_id"] == self.tenant_a
                            for row in tenant_audit_a))
        self.assertTrue(all(row["at"] == BASE_ISO
                            for row in tenant_audit_a))
        self.assertTrue(all(row["tenant_id"] == self.tenant_b
                            for row in tenant_audit_b))
        self.assertTrue(all(row["at"] == BASE_ISO
                            for row in tenant_audit_b))
        for row in tenant_audit_a + tenant_audit_b:
            for marker in SENTINEL_MARKERS + STACK_MARKERS:
                self.assertNotIn(marker, json.dumps(row, sort_keys=True))
        self.assertEqual(
            [row["id"] for row in tenant_audit_a],
            sorted((row["id"] for row in tenant_audit_a), reverse=True))
        raw_tables = json.dumps(self.snapshot_tables(), default=str)
        for marker in SENTINEL_MARKERS + STACK_MARKERS:
            self.assertNotIn(marker, raw_tables)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()["ok"])
        self.assertTrue(self.service.auth.verify_audit_chain()["ok"])
        self.assertTrue(self.service.tenant_audit.verify_chain()["ok"])

        # New A event appends only: prior rows/events byte-identical; B audit
        # response unchanged.
        status, _p, _h, _raw = self.request(
            "POST", "/api/pilot/readings",
            body=reading_for("synthetic-a479-site-a2", level=190000),
            cookie=self.cookie_a)
        self.assertEqual(status, 201)
        after_append = self.snapshot_tables()
        for table, old_rows in before.items():
            self.assertEqual(after_append[table][:len(old_rows)], old_rows)
            self.assertGreaterEqual(len(after_append[table]), len(old_rows))
        payload_a3, _raw_a3 = self.audit_get(self.cookie_a)
        self.assertEqual(
            payload_a3["items"][1:], payload_a1["items"])
        self.assertEqual(self.snapshot_tables(), after_append)
        payload_b2, raw_b2 = self.audit_get(self.cookie_b)
        self.assertEqual(payload_b2, payload_b)
        self.assertEqual(raw_b2, raw_b)
        self.assertEqual(self.snapshot_tables(), after_append)

        # No public mutation verb on the audit route mutates or appends rows.
        mutations = (
            ("POST", "/api/pilot/audit"),
            ("POST", "/api/pilot/audit/1"),
            ("PUT", "/api/pilot/audit"),
            ("PATCH", "/api/pilot/audit"),
            ("DELETE", "/api/pilot/audit"),
            ("DELETE", "/api/pilot/audit/1"),
        )
        for method, path in mutations:
            body = {"action": "forged"} if method in (
                "POST", "PUT", "PATCH") else {"confirm": "1"}
            status, payload, headers, raw = self.request(
                method, path, body=body, cookie=self.cookie_a)
            self.assertGreaterEqual(status, 400, (method, path, payload))
            self.assertNotIn("Set-Cookie", headers)
            for marker in SENTINEL_MARKERS + STACK_MARKERS:
                self.assertNotIn(marker, raw.decode("utf-8", errors="replace"))
        self.assertEqual(self.snapshot_tables(), after_append)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()["ok"])
        self.assertTrue(self.service.auth.verify_audit_chain()["ok"])
        self.assertTrue(self.service.tenant_audit.verify_chain()["ok"])
        # Public stores expose no audit update/delete/purge method.
        for store in (self.service.pilot_store, self.service.auth,
                      self.service.tenant_audit):
            for name in dir(store):
                lower = name.lower()
                if "audit" in lower:
                    for verb in ("update", "delete", "remove", "purge",
                                 "clear", "rewrite", "edit"):
                        self.assertNotIn(verb, lower, (type(store).__name__, name))


if __name__ == "__main__":
    unittest.main()

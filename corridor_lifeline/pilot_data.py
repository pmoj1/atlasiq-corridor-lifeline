"""Tenant-scoped pilot reading and audit persistence (P0-8/9 HTTP wiring).

Pilot data is deliberately kept out of the shared demonstration ledger
(``mining.sqlite3``) so the existing shared-token demo/agent/office/workflow
surfaces cannot read it. Every query requires a tenant_id derived from an
authenticated pilot session; record lookups are additionally guarded with
``TenantAuthStore.require_tenant`` in the service layer.
"""
import json
import secrets
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from .fuel_ingestion import audit_record


def _stamp(value=None):
    return (value or datetime.now(timezone.utc)).isoformat()


def _utc_iso(value):
    """Normalize a timezone-aware ISO timestamp to UTC for correct ordering."""
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Timestamp must include a timezone")
    return parsed.astimezone(timezone.utc).isoformat()


class PilotStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.path, timeout=5, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.executescript(
                "CREATE TABLE IF NOT EXISTS pilot_readings ("
                " id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, site_id TEXT NOT NULL,"
                " measured_at TEXT NOT NULL, measured_utc TEXT NOT NULL, imported_at TEXT NOT NULL,"
                " actor TEXT NOT NULL, source TEXT NOT NULL, payload TEXT NOT NULL);"
                " CREATE INDEX IF NOT EXISTS idx_pilot_readings_tenant_site"
                " ON pilot_readings(tenant_id, site_id, measured_utc);"
                " CREATE TABLE IF NOT EXISTS pilot_audit ("
                " id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL,"
                " tenant_id TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,"
                " entity_id TEXT, detail TEXT NOT NULL);"
                " CREATE INDEX IF NOT EXISTS idx_pilot_audit_tenant"
                " ON pilot_audit(tenant_id, id);")
            columns = {row[1] for row in self._db.execute("PRAGMA table_info(pilot_readings)")}
            if "measured_utc" not in columns:
                # Existing pilot DB from before timezone normalization.
                self._db.execute("ALTER TABLE pilot_readings ADD COLUMN measured_utc TEXT")
            rows = self._db.execute(
                "SELECT id, measured_at, payload FROM pilot_readings"
                " WHERE measured_utc IS NULL OR measured_utc=''").fetchall()
            for row in rows:
                try:
                    value = json.loads(row["payload"]).get("measured_at", row["measured_at"])
                    normalized = _utc_iso(value)
                except (TypeError, ValueError, json.JSONDecodeError):
                    normalized = ""
                self._db.execute("UPDATE pilot_readings SET measured_utc=? WHERE id=?",
                                 (normalized, row["id"]))
            self._db.commit()

    def close(self):
        with self._lock:
            self._db.close()

    @staticmethod
    def _reading(row):
        value = json.loads(row["payload"])
        value.update(id=row["id"], tenant_id=row["tenant_id"], imported_at=row["imported_at"],
                     actor=row["actor"], source=row["source"])
        return value

    def insert_readings(self, tenant_id, readings, *, actor, source):
        """Store validated readings + per-row audit records in one transaction.

        The caller supplies tenant_id from the authenticated session only.
        Returns [{'reading': ..., 'audit': ...}, ...].
        """
        if not tenant_id or not actor:
            raise ValueError("Tenant and authenticated actor are required")
        now_dt = datetime.now(timezone.utc)
        now = _stamp(now_dt)
        action = {"manual": "reading_manual", "csv_import": "reading_csv_import"}.get(source, "reading_" + str(source))
        stored = []
        with self._lock:
            try:
                self._db.execute("BEGIN IMMEDIATE")
                for reading in readings:
                    record_id = "rd_" + secrets.token_hex(12)
                    payload = json.dumps(reading, sort_keys=True, allow_nan=False)
                    audit = audit_record(reading, actor=actor, source=source, now=now_dt)
                    audit["reading_id"] = record_id
                    self._db.execute(
                        "INSERT INTO pilot_readings"
                        "(id,tenant_id,site_id,measured_at,measured_utc,imported_at,actor,source,payload)"
                        " VALUES (?,?,?,?,?,?,?,?,?)",
                        (record_id, tenant_id, reading["site_id"], reading["measured_at"],
                         _utc_iso(reading["measured_at"]), now, actor, source, payload))
                    self._db.execute(
                        "INSERT INTO pilot_audit(at,tenant_id,actor,action,entity_id,detail) VALUES(?,?,?,?,?,?)",
                        (now, tenant_id, actor, action, record_id, json.dumps(audit, sort_keys=True)))
                    stored.append({"reading": {**reading, "id": record_id, "tenant_id": tenant_id,
                                               "imported_at": now, "actor": actor, "source": source},
                                   "audit": audit})
                self._db.commit()
            except Exception:
                self._db.rollback()
                raise
        return stored

    def add_audit(self, tenant_id, actor, action, entity_id=None, detail=None):
        entry = {"at": _stamp(), "tenant_id": tenant_id, "actor": actor, "action": action,
                 "entity_id": entity_id, "detail": detail or {}}
        with self._lock:
            cursor = self._db.execute(
                "INSERT INTO pilot_audit(at,tenant_id,actor,action,entity_id,detail) VALUES(?,?,?,?,?,?)",
                (entry["at"], tenant_id, actor, action, entity_id,
                 json.dumps(entry["detail"], sort_keys=True, allow_nan=False)))
            self._db.commit()
            entry["id"] = cursor.lastrowid
        return entry

    def get_reading(self, record_id):
        with self._lock:
            row = self._db.execute("SELECT * FROM pilot_readings WHERE id=?", (record_id,)).fetchone()
        return self._reading(row) if row else None

    def list_readings(self, tenant_id, site_id=None, limit=100):
        limit = max(1, min(int(limit), 500))
        with self._lock:
            if site_id is None:
                rows = self._db.execute(
                    "SELECT * FROM pilot_readings WHERE tenant_id=?"
                    " ORDER BY measured_utc DESC, rowid DESC LIMIT ?", (tenant_id, limit)).fetchall()
            else:
                rows = self._db.execute(
                    "SELECT * FROM pilot_readings WHERE tenant_id=? AND site_id=?"
                    " ORDER BY measured_utc DESC, rowid DESC LIMIT ?", (tenant_id, site_id, limit)).fetchall()
        return [self._reading(row) for row in rows]

    def latest_reading(self, tenant_id, site_id):
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM pilot_readings WHERE tenant_id=? AND site_id=?"
                " ORDER BY measured_utc DESC, rowid DESC LIMIT 1", (tenant_id, site_id)).fetchone()
        return self._reading(row) if row else None

    def export_readings(self, tenant_id, site_id=None):
        with self._lock:
            if site_id is None:
                rows = self._db.execute(
                    "SELECT * FROM pilot_readings WHERE tenant_id=?"
                    " ORDER BY measured_utc ASC, rowid ASC", (tenant_id,)).fetchall()
            else:
                rows = self._db.execute(
                    "SELECT * FROM pilot_readings WHERE tenant_id=? AND site_id=?"
                    " ORDER BY measured_utc ASC, rowid ASC", (tenant_id, site_id)).fetchall()
        return [self._reading(row) for row in rows]

    def list_sites(self, tenant_id):
        with self._lock:
            rows = self._db.execute(
                "SELECT site_id, measured_at, imported_at FROM pilot_readings"
                " WHERE tenant_id=? ORDER BY site_id, measured_utc DESC, rowid DESC",
                (tenant_id,)).fetchall()
        sites = {}
        for row in rows:
            entry = sites.get(row["site_id"])
            if entry is None:
                sites[row["site_id"]] = {"site_id": row["site_id"], "reading_count": 1,
                                         "latest_measured_at": row["measured_at"],
                                         "latest_imported_at": row["imported_at"]}
            else:
                entry["reading_count"] += 1
        return [sites[key] for key in sorted(sites)]

    def list_audit(self, tenant_id, limit=200):
        limit = max(1, min(int(limit), 500))
        with self._lock:
            rows = self._db.execute(
                "SELECT id, at, tenant_id, actor, action, entity_id, detail FROM pilot_audit"
                " WHERE tenant_id=? ORDER BY id DESC LIMIT ?", (tenant_id, limit)).fetchall()
        result = []
        for row in rows:
            result.append({"id": row["id"], "at": row["at"], "tenant_id": row["tenant_id"],
                           "actor": row["actor"], "action": row["action"],
                           "entity_id": row["entity_id"], "detail": json.loads(row["detail"])})
        return result

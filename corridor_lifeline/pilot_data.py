"""Tenant-scoped pilot reading and audit persistence (P0-8/9 HTTP wiring).

Pilot data is deliberately kept out of the shared demonstration ledger
(``mining.sqlite3``) so the existing shared-token demo/agent/office/workflow
surfaces cannot read it. Every query requires a tenant_id derived from an
authenticated pilot session; record lookups are additionally guarded with
``TenantAuthStore.require_tenant`` in the service layer.
"""
import json
import os
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .fuel_ingestion import audit_record

MAX_OBSERVATION_CLOCK_SKEW_SECONDS = 300


def utc_instant(value):
    """Exact sortable UTC timestamp, without losing original provenance."""
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            return None
        return parsed.astimezone(timezone.utc).isoformat(timespec='microseconds')
    except (ValueError, TypeError, AttributeError, OverflowError):
        return None


def observation_cutoff():
    return (datetime.now(timezone.utc) + timedelta(
        seconds=MAX_OBSERVATION_CLOCK_SKEW_SECONDS)).isoformat(timespec='microseconds')


def _stamp(value=None):
    return (value or datetime.now(timezone.utc)).isoformat(timespec='microseconds')


class PilotStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.path, timeout=5, check_same_thread=False)
        # Pilot readings and audit trails are private customer data.
        os.chmod(self.path, 0o600)
        self._db.row_factory = sqlite3.Row
        self._db.create_function('utc_instant', 1, utc_instant, deterministic=True)
        with self._lock:
            self._db.executescript(
                "CREATE TABLE IF NOT EXISTS pilot_readings ("
                " id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, site_id TEXT NOT NULL,"
                " measured_at TEXT NOT NULL, imported_at TEXT NOT NULL,"
                " actor TEXT NOT NULL, source TEXT NOT NULL, payload TEXT NOT NULL);"
                " CREATE INDEX IF NOT EXISTS idx_pilot_readings_tenant_site"
                " ON pilot_readings(tenant_id, site_id, measured_at);"
                " CREATE TABLE IF NOT EXISTS pilot_audit ("
                " id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL,"
                " tenant_id TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,"
                " entity_id TEXT, detail TEXT NOT NULL);"
                " CREATE INDEX IF NOT EXISTS idx_pilot_audit_tenant"
                " ON pilot_audit(tenant_id, id);")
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
        if readings is None:
            raise ValueError("At least one reading is required")
        readings = list(readings)
        if not readings:
            raise ValueError("At least one reading is required")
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
                    audit = audit_record(reading, actor=actor,
                                         source='csv' if source == 'csv_import' else source,
                                         now=now_dt)
                    audit["reading_id"] = record_id
                    self._db.execute(
                        "INSERT INTO pilot_readings VALUES (?,?,?,?,?,?,?,?)",
                        (record_id, tenant_id, reading["site_id"], reading["measured_at"],
                         now, actor, source, payload))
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
            try:
                cursor = self._db.execute(
                    "INSERT INTO pilot_audit(at,tenant_id,actor,action,entity_id,detail) VALUES(?,?,?,?,?,?)",
                    (entry["at"], tenant_id, actor, action, entity_id,
                     json.dumps(entry["detail"], sort_keys=True, allow_nan=False)))
                self._db.commit()
            except Exception:
                self._db.rollback()
                raise
            entry["id"] = cursor.lastrowid
        return entry

    def delete_site_readings(self, tenant_id, site_id, *, actor):
        """Delete one tenant's readings for one site, with an append-only audit row.

        The lookup, deletion and audit insert share one immediate transaction so
        a failure leaves readings and audit untouched. A site with no readings
        for this tenant (including a site another tenant owns) returns 0 with no
        audit side effect, keeping foreign and nonexistent sites indistinguishable.
        """
        if not tenant_id or not actor:
            raise ValueError("Tenant and authenticated actor are required")
        now = _stamp()
        with self._lock:
            try:
                self._db.execute("BEGIN IMMEDIATE")
                row = self._db.execute(
                    "SELECT COUNT(*) FROM pilot_readings WHERE tenant_id=? AND site_id=?",
                    (tenant_id, site_id)).fetchone()
                count = row[0] if row else 0
                if count == 0:
                    self._db.rollback()
                    return 0
                self._db.execute(
                    "DELETE FROM pilot_readings WHERE tenant_id=? AND site_id=?",
                    (tenant_id, site_id))
                detail = {"site_id": site_id, "deleted_count": count, "deleted_at": now}
                self._db.execute(
                    "INSERT INTO pilot_audit(at,tenant_id,actor,action,entity_id,detail)"
                    " VALUES(?,?,?,?,?,?)",
                    (now, tenant_id, actor, "data_deletion", site_id,
                     json.dumps(detail, sort_keys=True, allow_nan=False)))
                self._db.commit()
                return count
            except Exception:
                self._db.rollback()
                raise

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
                     " ORDER BY utc_instant(measured_at) DESC, rowid DESC LIMIT ?", (tenant_id, limit)).fetchall()
            else:
                rows = self._db.execute(
                    "SELECT * FROM pilot_readings WHERE tenant_id=? AND site_id=?"
                     " ORDER BY utc_instant(measured_at) DESC, rowid DESC LIMIT ?", (tenant_id, site_id, limit)).fetchall()
        return [self._reading(row) for row in rows]

    def latest_reading(self, tenant_id, site_id):
        with self._lock:
            row = self._db.execute(
                 "SELECT * FROM pilot_readings WHERE tenant_id=? AND site_id=?"
                 " AND utc_instant(measured_at)<=?"
                 " ORDER BY utc_instant(measured_at) DESC, rowid DESC LIMIT 1",
                 (tenant_id, site_id, observation_cutoff())).fetchone()
        return self._reading(row) if row else None

    def export_readings(self, tenant_id, site_id=None):
        with self._lock:
            if site_id is None:
                rows = self._db.execute(
                    "SELECT * FROM pilot_readings WHERE tenant_id=?"
                     " ORDER BY utc_instant(measured_at) ASC, rowid ASC", (tenant_id,)).fetchall()
            else:
                rows = self._db.execute(
                    "SELECT * FROM pilot_readings WHERE tenant_id=? AND site_id=?"
                     " ORDER BY utc_instant(measured_at) ASC, rowid ASC", (tenant_id, site_id)).fetchall()
        return [self._reading(row) for row in rows]

    def list_sites(self, tenant_id):
        with self._lock:
            rows = self._db.execute(
                "SELECT site_id, COUNT(*) AS reading_count,"
                " (SELECT r.measured_at FROM pilot_readings r"
                " WHERE r.tenant_id=p.tenant_id AND r.site_id=p.site_id"
                " AND utc_instant(r.measured_at)<=?"
                " ORDER BY utc_instant(r.measured_at) DESC, r.rowid DESC LIMIT 1) AS latest_measured_at,"
                " MAX(imported_at) AS latest_imported_at FROM pilot_readings p"
                " WHERE tenant_id=? GROUP BY site_id ORDER BY site_id",
                (observation_cutoff(), tenant_id)).fetchall()
        return [{"site_id": row["site_id"], "reading_count": row["reading_count"],
                 "latest_measured_at": row["latest_measured_at"],
                 "latest_imported_at": row["latest_imported_at"]} for row in rows]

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

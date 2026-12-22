"""Tenant-scoped pilot reading and audit persistence (P0-8/9 HTTP wiring).

Pilot data is deliberately kept out of the shared demonstration ledger
(``mining.sqlite3``) so the existing shared-token demo/agent/office/workflow
surfaces cannot read it. Every query requires a tenant_id derived from an
authenticated pilot session; record lookups are additionally guarded with
``TenantAuthStore.require_tenant`` in the service layer.

Audit rows are append-only (SQLite no-update/no-delete triggers) and carry
a SHA-256 hash chain (tamper-evident against bypassing the triggers and
editing or deleting rows outside normal SQLite enforcement; it is not an
external immutable log) and per-tenant row/byte caps enforced inside the same
write transaction.
"""
import json
import math
import os
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import pilot_error_envelope
from .fuel_ingestion import audit_record
from .tenant_auth import (AUDIT_GENESIS, audit_entry_hash, prepare_private_sqlite,
                          verify_chain_rows)
from .tenant_audit import sanitize_audit_detail

MAX_OBSERVATION_CLOCK_SKEW_SECONDS = 300
MAX_LIST_LIMIT = 500
MAX_LIST_OFFSET = 100000
DEFAULT_MAX_READINGS_PER_TENANT = 5000
DEFAULT_MAX_AUDIT_PER_TENANT = 20000
DEFAULT_MAX_BYTES_PER_TENANT = 8 * 1024 * 1024


class PilotQuotaExceeded(Exception):
    """A per-tenant storage or audit cap would be exceeded; nothing was written."""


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


def _finite_float(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def reading_duplicate_identity(reading):
    """Canonical identity for an exact duplicate reading row (A49).

    Tenant scoping is applied by the SQL query; the identity covers site_id, the
    UTC instant of measured_at, numeric values and normalized optional delivery
    fields. Formatting-only differences (for example ``+08:00`` versus ``Z`` or
    ``185000`` versus ``185000.0``) identify the same row. Excludes derived
    runway and storage metadata (id/imported_at/actor/source). Returns None for
    malformed/legacy payloads so they never falsely match a valid import.
    """
    if not isinstance(reading, dict):
        return None
    site_id = reading.get('site_id')
    if not isinstance(site_id, str) or not site_id:
        return None
    measured = utc_instant(reading.get('measured_at'))
    if measured is None:
        return None
    numbers = []
    for field in ('tank_capacity_l', 'fuel_level_l', 'burn_lph', 'reserve_l'):
        number = _finite_float(reading.get(field))
        if number is None:
            return None
        numbers.append(number)
    delivery_at_raw = reading.get('next_delivery_at')
    if delivery_at_raw is None:
        delivery_at = None
    else:
        delivery_at = utc_instant(delivery_at_raw)
        if delivery_at is None:
            return None
    delivery_l_raw = reading.get('next_delivery_l')
    if delivery_l_raw is None:
        delivery_l = None
    else:
        delivery_l = _finite_float(delivery_l_raw)
        if delivery_l is None:
            return None
    confirmed = reading.get('delivery_confirmed')
    if not isinstance(confirmed, bool):
        return None
    return (site_id, measured, *numbers, delivery_at, delivery_l, confirmed)


class PilotStore:
    def __init__(self, path, *, max_readings_per_tenant=DEFAULT_MAX_READINGS_PER_TENANT,
                 max_audit_per_tenant=DEFAULT_MAX_AUDIT_PER_TENANT,
                 max_bytes_per_tenant=DEFAULT_MAX_BYTES_PER_TENANT):
        self.path = Path(path)
        self._memory = str(path) == ':memory:'
        if not self._memory:
            prepare_private_sqlite(self.path)
        self.max_readings_per_tenant = int(max_readings_per_tenant)
        self.max_audit_per_tenant = int(max_audit_per_tenant)
        self.max_bytes_per_tenant = int(max_bytes_per_tenant)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(path) if self._memory else str(self.path),
                                   timeout=5, check_same_thread=False)
        if not self._memory:
            # Pilot readings and audit trails are private customer data.
            os.chmod(self.path, 0o600)
        # Explicit connection durability/integrity settings (A589): keep the
        # default DELETE rollback journal (do not switch to WAL here), set
        # FULL synchronous, explicit 5000ms busy timeout and enforce FKs.
        self._db.execute('PRAGMA busy_timeout=5000')
        self._db.execute('PRAGMA synchronous=FULL')
        self._db.execute('PRAGMA foreign_keys=ON')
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
                " entity_id TEXT, detail TEXT NOT NULL,"
                " prev_hash TEXT NOT NULL DEFAULT '', entry_hash TEXT NOT NULL DEFAULT '');"
                " CREATE INDEX IF NOT EXISTS idx_pilot_audit_tenant"
                " ON pilot_audit(tenant_id, id);")
            self._ensure_audit_chain()
            self._ensure_append_only_triggers()
            self._db.commit()

    def _ensure_append_only_triggers(self):
        """Reject UPDATE/DELETE on the audit table at the SQLite level.

        Created after ``_ensure_audit_chain`` so the one-time legacy empty-chain
        backfill on first open can complete; normal appends remain INSERT-only.
        """
        self._db.execute(
            "CREATE TRIGGER IF NOT EXISTS trg_pilot_audit_no_update"
            " BEFORE UPDATE ON pilot_audit"
            " BEGIN SELECT RAISE(ABORT, 'pilot_audit is append-only'); END")
        self._db.execute(
            "CREATE TRIGGER IF NOT EXISTS trg_pilot_audit_no_delete"
            " BEFORE DELETE ON pilot_audit"
            " BEGIN SELECT RAISE(ABORT, 'pilot_audit is append-only'); END")

    def close(self):
        with self._lock:
            self._db.close()

    @staticmethod
    def _audit_fields(row_id, at, tenant_id, actor, action, entity_id, detail):
        return [row_id, at, tenant_id, actor, action, entity_id, detail]

    def _ensure_audit_chain(self):
        columns = {row[1] for row in self._db.execute("PRAGMA table_info(pilot_audit)")}
        if not columns:
            return
        if "prev_hash" not in columns:
            self._db.execute("ALTER TABLE pilot_audit ADD COLUMN prev_hash TEXT NOT NULL DEFAULT ''")
        if "entry_hash" not in columns:
            self._db.execute("ALTER TABLE pilot_audit ADD COLUMN entry_hash TEXT NOT NULL DEFAULT ''")
        rows = self._db.execute(
            "SELECT id,at,tenant_id,actor,action,entity_id,detail,prev_hash,entry_hash"
            " FROM pilot_audit ORDER BY id ASC").fetchall()
        # Backfill only legacy rows with empty chain fields; never silently
        # repair a populated-but-invalid chain (tampering must remain detectable).
        if not any(not row["prev_hash"] or not row["entry_hash"] for row in rows):
            return
        prev = AUDIT_GENESIS
        for row in rows:
            if row["prev_hash"] and row["entry_hash"]:
                prev = row["entry_hash"]
                continue
            fields = self._audit_fields(row["id"], row["at"], row["tenant_id"], row["actor"],
                                        row["action"], row["entity_id"], row["detail"])
            expected = audit_entry_hash(prev, fields)
            self._db.execute(
                "UPDATE pilot_audit SET prev_hash=?, entry_hash=? WHERE id=?",
                (prev, expected, row["id"]))
            prev = expected

    def _append_audit_locked(self, at, tenant_id, actor, action, entity_id, detail_json):
        """Append one hash-chained audit row; caller holds lock + transaction."""
        last = self._db.execute(
            "SELECT id, entry_hash FROM pilot_audit ORDER BY id DESC LIMIT 1").fetchone()
        next_id = (last["id"] + 1) if last else 1
        prev = last["entry_hash"] if last and last["entry_hash"] else AUDIT_GENESIS
        fields = self._audit_fields(next_id, at, tenant_id, actor, action, entity_id, detail_json)
        entry_hash = audit_entry_hash(prev, fields)
        self._db.execute(
            "INSERT INTO pilot_audit(id,at,tenant_id,actor,action,entity_id,detail,prev_hash,entry_hash)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (next_id, at, tenant_id, actor, action, entity_id, detail_json, prev, entry_hash))
        return next_id

    def _quota_snapshot_locked(self, tenant_id):
        readings = self._db.execute(
            "SELECT COUNT(*), COALESCE(SUM(LENGTH(payload)), 0) FROM pilot_readings WHERE tenant_id=?",
            (tenant_id,)).fetchone()
        audits = self._db.execute(
            "SELECT COUNT(*), COALESCE(SUM(LENGTH(detail)), 0) FROM pilot_audit WHERE tenant_id=?",
            (tenant_id,)).fetchone()
        return readings[0], readings[1], audits[0], audits[1]

    def verify_audit_chain(self):
        """Verify the full pilot audit hash chain (rows ordered by id)."""
        with self._lock:
            rows = self._db.execute(
                "SELECT id,at,tenant_id,actor,action,entity_id,detail,prev_hash,entry_hash"
                " FROM pilot_audit ORDER BY id ASC").fetchall()
        tuples = [(row["id"], row["prev_hash"], row["entry_hash"],
                   self._audit_fields(row["id"], row["at"], row["tenant_id"], row["actor"],
                                      row["action"], row["entity_id"], row["detail"]))
                  for row in rows]
        return verify_chain_rows(tuples)

    @staticmethod
    def _reading(row):
        value = json.loads(row["payload"])
        value.update(id=row["id"], tenant_id=row["tenant_id"], imported_at=row["imported_at"],
                     actor=row["actor"], source=row["source"])
        return value

    def insert_readings(self, tenant_id, readings, *, actor, source,
                        request_id=None):
        """Store validated readings + per-row audit records in one transaction.

        The caller supplies tenant_id from the authenticated session only.
        Returns [{'reading': ..., 'audit': ...}, ...]. Per-tenant row and byte
        caps are checked atomically with the inserts; if exceeded nothing is
        written and PilotQuotaExceeded is raised.
        """
        if not tenant_id or not actor:
            raise ValueError("Tenant and authenticated actor are required")
        if readings is None:
            raise ValueError("At least one reading is required")
        readings = list(readings)
        if not readings:
            raise ValueError("At least one reading is required")
        if request_id is not None:
            request_id = pilot_error_envelope.resolve_request_id(request_id)
        now_dt = datetime.now(timezone.utc)
        now = _stamp(now_dt)
        action = {"manual": "reading_manual", "csv_import": "reading_csv_import"}.get(source, "reading_" + str(source))
        prepared = []
        for reading in readings:
            record_id = "rd_" + secrets.token_hex(12)
            payload = json.dumps(reading, sort_keys=True, allow_nan=False)
            audit = audit_record(reading, actor=actor,
                                 source='csv' if source == 'csv_import' else source,
                                 now=now_dt)
            audit["reading_id"] = record_id
            if request_id is not None:
                audit["request_id"] = request_id
            detail_json = json.dumps(audit, sort_keys=True, allow_nan=False)
            prepared.append((record_id, reading, payload, audit, detail_json))
        incoming_count = len(prepared)
        incoming_bytes = (sum(len(item[2]) for item in prepared)
                          + sum(len(item[4]) for item in prepared))
        stored = []
        with self._lock:
            try:
                self._db.execute("BEGIN IMMEDIATE")
                reading_count, reading_bytes, audit_count, audit_bytes = self._quota_snapshot_locked(tenant_id)
                if (reading_count + incoming_count > self.max_readings_per_tenant
                        or audit_count + incoming_count > self.max_audit_per_tenant
                        or reading_bytes + audit_bytes + incoming_bytes > self.max_bytes_per_tenant):
                    raise PilotQuotaExceeded("Pilot storage quota reached; no rows written")
                for record_id, reading, payload, audit, detail_json in prepared:
                    self._db.execute(
                        "INSERT INTO pilot_readings VALUES (?,?,?,?,?,?,?,?)",
                        (record_id, tenant_id, reading["site_id"], reading["measured_at"],
                         now, actor, source, payload))
                    self._append_audit_locked(now, tenant_id, actor, action, record_id, detail_json)
                    stored.append({"reading": {**reading, "id": record_id, "tenant_id": tenant_id,
                                               "imported_at": now, "actor": actor, "source": source},
                                   "audit": audit})
                self._db.commit()
            except Exception:
                self._db.rollback()
                raise
        return stored

    def insert_csv_readings(self, tenant_id, readings, *, actor, row_numbers=None,
                            request_id=None):
        """Store validated CSV readings, skipping exact duplicate rows (A49).

        A row is an exact duplicate when this tenant already stores the same
        site_id, UTC measured instant, values and normalized delivery fields.
        Existing rows are checked inside the same BEGIN IMMEDIATE transaction
        as the inserts, so concurrent duplicate imports skip rather than
        double-insert. Duplicates consume no reading/audit-row quota and do not
        create new reading_csv_import rows; when any are skipped, one
        csv_import_duplicates_skipped summary audit row records the outcome.
        Returns {'stored': [...], 'duplicates': [...]} where each duplicate
        has row/site_id/measured_at/existing_reading_id.
        """
        if not tenant_id or not actor:
            raise ValueError("Tenant and authenticated actor are required")
        if readings is None:
            raise ValueError("At least one reading is required")
        readings = list(readings)
        if not readings:
            raise ValueError("At least one reading is required")
        if row_numbers is None:
            row_numbers = list(range(2, len(readings) + 2))
        else:
            row_numbers = list(row_numbers)
            if len(row_numbers) != len(readings):
                raise ValueError("row_numbers must match readings")
        if request_id is not None:
            request_id = pilot_error_envelope.resolve_request_id(request_id)
        now_dt = datetime.now(timezone.utc)
        now = _stamp(now_dt)
        prepared = []
        duplicates = []
        summary_detail_json = None
        stored = []
        with self._lock:
            try:
                self._db.execute("BEGIN IMMEDIATE")
                existing = {}
                rows = self._db.execute(
                    "SELECT id, payload FROM pilot_readings WHERE tenant_id=?"
                    " ORDER BY rowid ASC", (tenant_id,)).fetchall()
                for row in rows:
                    try:
                        payload_reading = json.loads(row["payload"])
                    except (TypeError, ValueError):
                        continue
                    identity = reading_duplicate_identity(payload_reading)
                    if identity is not None and identity not in existing:
                        existing[identity] = row["id"]
                for reading, row_number in zip(readings, row_numbers):
                    identity = reading_duplicate_identity(reading)
                    if identity is None:
                        raise ValueError("validated reading required for CSV duplicate detection")
                    if identity in existing:
                        duplicates.append({
                            'row': int(row_number),
                            'site_id': reading['site_id'],
                            'measured_at': reading['measured_at'],
                            'existing_reading_id': existing[identity],
                        })
                        continue
                    record_id = "rd_" + secrets.token_hex(12)
                    payload = json.dumps(reading, sort_keys=True, allow_nan=False)
                    audit = audit_record(reading, actor=actor, source='csv', now=now_dt)
                    audit["reading_id"] = record_id
                    if request_id is not None:
                        audit["request_id"] = request_id
                    detail_json = json.dumps(audit, sort_keys=True, allow_nan=False)
                    prepared.append((record_id, reading, payload, audit, detail_json))
                    existing[identity] = record_id
                if duplicates:
                    summary_detail_json = json.dumps({
                        'imported': len(prepared),
                        'duplicates': len(duplicates),
                        'duplicate_rows': duplicates,
                    }, sort_keys=True, allow_nan=False)
                incoming_count = len(prepared)
                incoming_bytes = (sum(len(item[2]) for item in prepared)
                                  + sum(len(item[4]) for item in prepared))
                if summary_detail_json is not None:
                    incoming_bytes += len(summary_detail_json)
                reading_count, reading_bytes, audit_count, audit_bytes = (
                    self._quota_snapshot_locked(tenant_id))
                extra_audit_rows = 1 if summary_detail_json is not None else 0
                if (reading_count + incoming_count > self.max_readings_per_tenant
                        or audit_count + incoming_count + extra_audit_rows > self.max_audit_per_tenant
                        or reading_bytes + audit_bytes + incoming_bytes > self.max_bytes_per_tenant):
                    raise PilotQuotaExceeded("Pilot storage quota reached; no rows written")
                for record_id, reading, payload, audit, detail_json in prepared:
                    self._db.execute(
                        "INSERT INTO pilot_readings VALUES (?,?,?,?,?,?,?,?)",
                        (record_id, tenant_id, reading["site_id"], reading["measured_at"],
                         now, actor, "csv_import", payload))
                    self._append_audit_locked(now, tenant_id, actor, "reading_csv_import",
                                              record_id, detail_json)
                    stored.append({"reading": {**reading, "id": record_id, "tenant_id": tenant_id,
                                               "imported_at": now, "actor": actor,
                                               "source": "csv_import"},
                                   "audit": audit})
                if summary_detail_json is not None:
                    self._append_audit_locked(now, tenant_id, actor,
                                              "csv_import_duplicates_skipped", None,
                                              summary_detail_json)
                self._db.commit()
            except Exception:
                self._db.rollback()
                raise
        return {'stored': stored, 'duplicates': duplicates}

    def add_audit(self, tenant_id, actor, action, entity_id=None, detail=None):
        """Append one hash-chained audit row with secret/PII-redacted detail."""
        at = _stamp()
        entry = {"at": at, "tenant_id": tenant_id, "actor": actor, "action": action,
                 "entity_id": entity_id,
                 "detail": sanitize_audit_detail(detail)}
        detail_json = json.dumps(entry["detail"], sort_keys=True, allow_nan=False)
        entry_id = None
        with self._lock:
            try:
                self._db.execute("BEGIN IMMEDIATE")
                _, _, audit_count, audit_bytes = self._quota_snapshot_locked(tenant_id)
                if (audit_count + 1 > self.max_audit_per_tenant
                        or audit_bytes + len(detail_json) > self.max_bytes_per_tenant):
                    raise PilotQuotaExceeded("Audit storage quota reached; nothing recorded")
                entry_id = self._append_audit_locked(at, tenant_id, actor, action, entity_id, detail_json)
                self._db.commit()
            except Exception:
                self._db.rollback()
                raise
        entry["id"] = entry_id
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
                detail_json = json.dumps(detail, sort_keys=True, allow_nan=False)
                _, _, audit_count, audit_bytes = self._quota_snapshot_locked(tenant_id)
                if (audit_count + 1 > self.max_audit_per_tenant
                        or audit_bytes + len(detail_json) > self.max_bytes_per_tenant):
                    raise PilotQuotaExceeded("Audit storage quota reached; nothing deleted")
                self._append_audit_locked(now, tenant_id, actor, "data_deletion", site_id, detail_json)
                self._db.commit()
                return count
            except Exception:
                self._db.rollback()
                raise

    def get_reading(self, record_id):
        with self._lock:
            row = self._db.execute("SELECT * FROM pilot_readings WHERE id=?", (record_id,)).fetchone()
        return self._reading(row) if row else None

    def list_readings(self, tenant_id, site_id=None, limit=100, offset=0):
        limit = max(1, min(int(limit), MAX_LIST_LIMIT))
        offset = max(0, min(int(offset), MAX_LIST_OFFSET))
        with self._lock:
            if site_id is None:
                rows = self._db.execute(
                    "SELECT * FROM pilot_readings WHERE tenant_id=?"
                    " ORDER BY utc_instant(measured_at) DESC, rowid DESC LIMIT ? OFFSET ?",
                    (tenant_id, limit, offset)).fetchall()
            else:
                rows = self._db.execute(
                    "SELECT * FROM pilot_readings WHERE tenant_id=? AND site_id=?"
                    " ORDER BY utc_instant(measured_at) DESC, rowid DESC LIMIT ? OFFSET ?",
                    (tenant_id, site_id, limit, offset)).fetchall()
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

    def list_audit(self, tenant_id, limit=200, offset=0):
        limit = max(1, min(int(limit), MAX_LIST_LIMIT))
        offset = max(0, min(int(offset), MAX_LIST_OFFSET))
        with self._lock:
            rows = self._db.execute(
                "SELECT id, at, tenant_id, actor, action, entity_id, detail FROM pilot_audit"
                " WHERE tenant_id=? ORDER BY id DESC LIMIT ? OFFSET ?",
                (tenant_id, limit, offset)).fetchall()
        result = []
        for row in rows:
            result.append({"id": row["id"], "at": row["at"], "tenant_id": row["tenant_id"],
                           "actor": row["actor"], "action": row["action"],
                           "entity_id": row["entity_id"], "detail": json.loads(row["detail"])})
        return result

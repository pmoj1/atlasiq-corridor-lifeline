#!/usr/bin/env python3
"""Read-only local operations check for AtlasIQ data directories.

Stdlib only, no network calls, no writes: opens SQLite files with mode=ro,
never creates/migrates databases, and never prints secrets, hashes, cookies,
customer readings or raw audit detail JSON. Actor emails in pilot audit rows
are replaced by an 8-character SHA-256 reference.

Usage:
    python scripts/ops_check.py --data-dir output/mining

Exit code is 1 if an existing database fails its integrity check or cannot
be read; 0 otherwise (missing databases are reported, not created).
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
from datetime import datetime, timezone

DATABASES = ("mining.sqlite3", "auth.sqlite3", "pilot.sqlite3")


def _flag_state(environ, name):
    if name not in environ:
        return "unset (default false)"
    value = environ[name]
    if value in ("true", "false"):
        return value
    return "invalid (startup fails closed)"


def _iso_utc(epoch):
    try:
        return datetime.fromtimestamp(float(epoch), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _actor_ref(actor):
    if not actor:
        return None
    return hashlib.sha256(str(actor).strip().lower().encode("utf-8")).hexdigest()[:8]


def _connect_readonly(path):
    # Path.as_uri() percent-encodes spaces/special characters; mode=ro opens
    # without creating a missing file and prevents any write statements.
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)


def _tables(db):
    return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _inspect_auth(path, limit):
    db = _connect_readonly(path)
    try:
        tables = _tables(db)
        report = {"tables": sorted(tables)}
        for table in ("tenants", "users", "sessions", "auth_audit"):
            if table in tables:
                report[table + "_count"] = db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            else:
                report.setdefault("missing_tables", []).append(table)
        if "sessions" in tables:
            report["active_sessions"] = db.execute(
                "SELECT COUNT(*) FROM sessions WHERE revoked=0 AND expires_at>?",
                (datetime.now(tz=timezone.utc).timestamp(),)).fetchone()[0]
        entries = []
        if "auth_audit" in tables:
            rows = db.execute(
                "SELECT at,event,user_id,tenant_id,detail FROM auth_audit ORDER BY id DESC LIMIT ?",
                (limit,)).fetchall()
            for at, event, user_id, tenant_id, detail in rows:
                entries.append({"at": _iso_utc(at), "event": event, "user_id": user_id,
                                "tenant_id": tenant_id, "detail": (detail or "")[:60]})
        report["recent_auth_audit"] = entries
        return report, None
    finally:
        db.close()


def _inspect_pilot(path, limit):
    db = _connect_readonly(path)
    try:
        tables = _tables(db)
        report = {"tables": sorted(tables)}
        for table in ("pilot_readings", "pilot_audit"):
            if table in tables:
                report[table + "_count"] = db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            else:
                report.setdefault("missing_tables", []).append(table)
        if "pilot_readings" in tables:
            report["readings_by_tenant"] = {
                tenant: count for tenant, count in db.execute(
                    "SELECT tenant_id, COUNT(*) FROM pilot_readings GROUP BY tenant_id ORDER BY tenant_id")}
        if "pilot_audit" in tables:
            report["audit_by_tenant"] = {
                tenant: count for tenant, count in db.execute(
                    "SELECT tenant_id, COUNT(*) FROM pilot_audit GROUP BY tenant_id ORDER BY tenant_id")}
            rows = db.execute(
                "SELECT at,tenant_id,actor,action,entity_id FROM pilot_audit ORDER BY id DESC LIMIT ?",
                (limit,)).fetchall()
            # detail JSON is deliberately omitted: it contains actor emails and
            # reading fields, which are customer-confidential.
            report["recent_pilot_audit"] = [
                {"at": at, "tenant_id": tenant_id, "actor_ref": _actor_ref(actor),
                 "action": action, "entity_id": entity_id}
                for at, tenant_id, actor, action, entity_id in rows]
        return report, None
    finally:
        db.close()


def build_report(data_dir, environ=None, limit=20):
    environ = os.environ if environ is None else environ
    directory = Path(data_dir)
    report = {
        "data_dir": str(directory),
        "mode": "read-only (no network, no writes)",
        "flags": {name: _flag_state(environ, name)
                  for name in ("ATLASIQ_PILOT_ONLY", "ATLASIQ_CLOUD_AUTO_AI")},
        "databases": {},
    }
    limit = max(1, min(int(limit), 200))
    healthy = True
    for name in DATABASES:
        path = directory / name
        entry = {"exists": path.is_file()}
        if not path.is_file():
            entry["integrity"] = "missing"
            report["databases"][name] = entry
            continue
        entry["size_bytes"] = path.stat().st_size
        try:
            db = _connect_readonly(path)
            try:
                result = [row[0] for row in db.execute("PRAGMA integrity_check").fetchall()]
                entry["integrity"] = "ok" if result == ["ok"] else "failed: " + "; ".join(map(str, result))[:120]
                if entry["integrity"] != "ok":
                    healthy = False
            finally:
                db.close()
            if entry["integrity"] == "ok":
                if name == "auth.sqlite3":
                    details, _ = _inspect_auth(path, limit)
                elif name == "pilot.sqlite3":
                    details, _ = _inspect_pilot(path, limit)
                else:
                    db = _connect_readonly(path)
                    try:
                        tables = sorted(_tables(db))
                    finally:
                        db.close()
                    details = {"tables_count": len(tables)}
                entry.update(details)
        except sqlite3.Error as exc:
            healthy = False
            entry["integrity"] = "unreadable"
            entry["error"] = type(exc).__name__
        report["databases"][name] = entry
    report["healthy"] = healthy
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description="Read-only AtlasIQ data/audit check (no network, no writes)")
    parser.add_argument("--data-dir", default=os.environ.get("ATLASIQ_DATA_DIR", "output/mining"))
    parser.add_argument("--limit", type=int, default=20, help="recent audit rows per database (1-200)")
    args = parser.parse_args(argv)
    if not 1 <= args.limit <= 200:
        parser.error("--limit must be from 1 to 200")
    report = build_report(args.data_dir, limit=args.limit)
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))
    return 0 if report["healthy"] else 1


if __name__ == "__main__":
    sys.exit(main())

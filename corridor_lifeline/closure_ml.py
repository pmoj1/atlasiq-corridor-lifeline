"""AtlasIQ closure ML backend: logger, predictor, audit loop (stdlib only).

Built 2026-12-24 on founder approval. Backend-only; no live polling here --
callers inject feed snapshots (e.g. Main Roads WA WebEOC-style records) via
``ClosureLogger.ingest_snapshot``. A scheduler/deployment wiring that polling
is deliberately NOT part of this module.

1. Logger: snapshot store + diff. A record present in a source snapshot is
   open; changed fields = updated; a previously-open record absent from the
   next snapshot of the same source = reopened, with the snapshot time as
   first-seen-open timestamp. That disappearance-as-reopen archive is the
   moat mechanism: agency feeds are live-only and do not archive reopenings.
2. Predictor: log-normal survival-style duration model per cause group
   (flood_cyclone / bushfire / other), seeded from the sourced 2025-2026
   WA dataset (fixtures/corridor-closure-seed-2025-2026.csv, 109 rows,
   15 known durations). Small samples are shrunk toward the pooled fit.
   Outputs carry sample size and an explicit early-estimate label;
   ``calibrated=False`` until audit coverage proves otherwise.
3. Audit loop: predictions recorded per event, scored on reopen
   (absolute % error vs P50, P80 coverage), calibration summary, and
   parameter refit from completed events + seed durations.

Honesty boundary: P50/P80 are early estimates from a small, long-event-
skewed sample (known durations skew long because big events get reopenings
reported). Never present as calibrated reopening prediction. No network,
no secrets, no frontend. NOT YET READY FOR PILOTS.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import sqlite3
import statistics
from datetime import datetime, timezone
from pathlib import Path

_NORM = statistics.NormalDist()
GROUPS = ("flood_cyclone", "bushfire", "other")
EARLY_ESTIMATE_LABEL = "early_estimate_not_calibrated"

# Seed durations (days) from sourced dataset known-duration rows, grouped by
# the 2026-12-24 model run: flood/cyclone n=6 P50 6.7d P80 11.5d;
# bushfire n=4 P50 0.5d P80 1.3d. Raw values kept so refits stay auditable;
# seed CSV import can rebuild these from source rows.
SEED_DURATIONS_DAYS = {
    "flood_cyclone": [8.0, 2.0, 8.0, 11.0, 11.0, 6.0, 0.083],
    "bushfire": [0.5, 0.5, 2.0, 0.126],
    "other": [4.0, 39.0, 1.5, 0.031],
}


def classify_cause(cause: str) -> str:
    c = (cause or "").lower()
    if any(k in c for k in ("fire", "bushfire", "smoke")):
        return "bushfire"
    if any(k in c for k in ("flood", "cyclone", "rain", "water", "wet",
                            "zelia", "narelle", "sean", "storm", "washout")):
        return "flood_cyclone"
    return "other"


def _fit_lognormal(durations):
    logs = [math.log(max(d, 1e-3)) for d in durations]
    mu = statistics.fmean(logs)
    sigma = statistics.pstdev(logs) if len(logs) > 1 else 1.0
    return mu, max(sigma, 0.2)


class ClosureDurationPredictor:
    """Log-normal duration model per cause group with pooled shrinkage."""

    def __init__(self, durations_by_group=None):
        self.durations = {g: list(v) for g, v in
                          (durations_by_group or SEED_DURATIONS_DAYS).items()}
        for g in GROUPS:
            self.durations.setdefault(g, [])
        self._refit()

    def _refit(self):
        pooled = [d for v in self.durations.values() for d in v]
        self.pooled_params = _fit_lognormal(pooled) if pooled else (0.0, 1.0)
        self.params = {}
        for g, vals in self.durations.items():
            if not vals:
                self.params[g] = self.pooled_params
                continue
            mu, sigma = _fit_lognormal(vals)
            w = len(vals) / (len(vals) + 2.0)  # shrink small samples to pooled
            pmu, psig = self.pooled_params
            self.params[g] = (w * mu + (1 - w) * pmu,
                              w * sigma + (1 - w) * psig)

    def add_completed(self, group, duration_days):
        if group not in GROUPS or duration_days is None or duration_days <= 0:
            raise ValueError("valid group and positive duration required")
        self.durations[group].append(float(duration_days))
        self._refit()

    def _cdf(self, group, days):
        if days <= 0:
            return 0.0
        mu, sigma = self.params[group]
        return _NORM.cdf((math.log(days) - mu) / sigma)

    def _quantile(self, group, q):
        mu, sigma = self.params[group]
        return math.exp(mu + sigma * _NORM.inv_cdf(q))

    def predict(self, cause, elapsed_days=0.0, runway_hours=None):
        group = classify_cause(cause) if cause not in GROUPS else cause
        elapsed = max(float(elapsed_days or 0.0), 0.0)
        f_elapsed = self._cdf(group, elapsed) if elapsed else 0.0

        def conditional_remaining(q):
            target = f_elapsed + q * (1.0 - f_elapsed)
            return max(self._quantile(group, min(target, 0.999)) - elapsed, 0.0)

        result = {
            "cause_group": group,
            "sample_size": len(self.durations[group]),
            "label": EARLY_ESTIMATE_LABEL,
            "calibrated": False,
            "p50_total_days": round(self._quantile(group, 0.5), 3),
            "p80_total_days": round(self._quantile(group, 0.8), 3),
            "p50_remaining_days": round(conditional_remaining(0.5), 3),
            "p80_remaining_days": round(conditional_remaining(0.8), 3),
            "elapsed_days": elapsed,
        }
        if runway_hours is not None:
            runway_days = float(runway_hours) / 24.0
            horizon = elapsed + runway_days
            denom = 1.0 - f_elapsed
            breach = (1.0 - self._cdf(group, horizon)) / denom if denom > 0 else 0.0
            result["runway_hours"] = float(runway_hours)
            result["breach_probability"] = round(min(max(breach, 0.0), 1.0), 4)
        return result


def _parse_duration(raw):
    raw = (raw or "").strip()
    if not raw or raw.lower() == "unknown":
        return None
    if raw.startswith("<"):
        try:
            return float(raw[1:]) / 2.0  # "<1" day -> 0.5 midpoint, flagged in notes upstream
        except ValueError:
            return None
    try:
        return float(raw)
    except ValueError:
        return None


def load_seed_csv(path):
    """Import 109-row sourced dataset format. Returns rows + durations by group."""
    rows, durations = [], {g: [] for g in GROUPS}
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            dur = _parse_duration(row.get("duration_days_or_unknown"))
            group = classify_cause(row.get("cause", ""))
            rows.append({**row, "cause_group": group, "duration_days": dur})
            if dur is not None:
                durations[group].append(dur)
    return {"rows": rows, "durations_by_group": durations,
            "row_count": len(rows),
            "known_duration_count": sum(len(v) for v in durations.values())}


def _iso(ts):
    if isinstance(ts, datetime):
        return ts.astimezone(timezone.utc).isoformat()
    return str(ts)


class ClosureLogger:
    """Snapshot-diff closure logger with prediction audit (SQLite)."""

    def __init__(self, db_path=":memory:", predictor=None):
        self.db = sqlite3.connect(db_path)
        self.db.row_factory = sqlite3.Row
        self.predictor = predictor or ClosureDurationPredictor()
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS closure_snapshots(
          id INTEGER PRIMARY KEY, source TEXT, observed_at TEXT,
          record_count INTEGER, content_hash TEXT,
          UNIQUE(source, observed_at, content_hash));
        CREATE TABLE IF NOT EXISTS closure_events(
          id INTEGER PRIMARY KEY, source TEXT, external_id TEXT,
          road TEXT, segment TEXT, cause TEXT, cause_group TEXT,
          restriction_type TEXT, source_url TEXT, status TEXT,
          first_seen_closed_at TEXT, last_seen_closed_at TEXT,
          first_seen_open_at TEXT, duration_days REAL,
          UNIQUE(source, external_id, first_seen_closed_at));
        CREATE TABLE IF NOT EXISTS closure_predictions(
          id INTEGER PRIMARY KEY, event_id INTEGER, issued_at TEXT,
          cause_group TEXT, p50_total_days REAL, p80_total_days REAL,
          sample_size INTEGER, label TEXT,
          actual_duration_days REAL, abs_pct_error REAL, within_p80 INTEGER,
          scored_at TEXT);
        """)
        self.db.commit()

    @staticmethod
    def _external_id(record):
        if record.get("external_id"):
            return str(record["external_id"])
        # Identity is road+segment; cause/restriction are mutable updates.
        key = "|".join(str(record.get(k, "")) for k in ("road", "segment"))
        return hashlib.sha256(key.encode()).hexdigest()[:24]

    def ingest_snapshot(self, source, observed_at, records):
        """Diff one feed snapshot. Returns opened/updated/reopened event ids."""
        observed = _iso(observed_at)
        normalised = []
        for r in records:
            rec = dict(r)
            rec["external_id"] = self._external_id(rec)
            normalised.append(rec)
        content_hash = hashlib.sha256(json.dumps(
            sorted(normalised, key=lambda r: r["external_id"]),
            sort_keys=True, default=str).encode()).hexdigest()
        cur = self.db.execute(
            "INSERT OR IGNORE INTO closure_snapshots"
            "(source,observed_at,record_count,content_hash) VALUES(?,?,?,?)",
            (source, observed, len(normalised), content_hash))
        if cur.rowcount == 0:
            self.db.commit()
            return {"duplicate_snapshot": True, "opened": [], "updated": [],
                    "reopened": []}
        opened, updated, reopened = [], [], []
        seen = set()
        for rec in normalised:
            seen.add(rec["external_id"])
            row = self.db.execute(
                "SELECT * FROM closure_events WHERE source=? AND external_id=?"
                " AND status='open'", (source, rec["external_id"])).fetchone()
            if row is None:
                cur = self.db.execute(
                    "INSERT INTO closure_events(source,external_id,road,segment,"
                    "cause,cause_group,restriction_type,source_url,status,"
                    "first_seen_closed_at,last_seen_closed_at)"
                    " VALUES(?,?,?,?,?,?,?,?, 'open',?,?)",
                    (source, rec["external_id"], rec.get("road"), rec.get("segment"),
                     rec.get("cause"), classify_cause(rec.get("cause", "")),
                     rec.get("restriction_type"), rec.get("source_url"),
                     observed, observed))
                opened.append(cur.lastrowid)
            else:
                changed = any((row[k] or "") != (rec.get(k) or "") for k in
                              ("road", "segment", "cause", "restriction_type"))
                self.db.execute(
                    "UPDATE closure_events SET road=?,segment=?,cause=?,"
                    "cause_group=?,restriction_type=?,source_url=?,"
                    "last_seen_closed_at=? WHERE id=?",
                    (rec.get("road"), rec.get("segment"), rec.get("cause"),
                     classify_cause(rec.get("cause", "")),
                     rec.get("restriction_type"), rec.get("source_url"),
                     observed, row["id"]))
                if changed:
                    updated.append(row["id"])
        stale = self.db.execute(
            "SELECT * FROM closure_events WHERE source=? AND status='open'",
            (source,)).fetchall()
        for row in stale:
            if row["external_id"] in seen:
                continue
            duration = None
            try:
                start = datetime.fromisoformat(row["first_seen_closed_at"])
                end = datetime.fromisoformat(observed)
                duration = round((end - start).total_seconds() / 86400.0, 4)
            except ValueError:
                pass
            self.db.execute(
                "UPDATE closure_events SET status='reopened',"
                "first_seen_open_at=?,duration_days=? WHERE id=?",
                (observed, duration, row["id"]))
            reopened.append(row["id"])
            if duration and duration > 0:
                self._score_event(row["id"], duration, observed)
        self.db.commit()
        return {"duplicate_snapshot": False, "opened": opened,
                "updated": updated, "reopened": reopened}

    def record_prediction(self, event_id, issued_at=None, runway_hours=None):
        row = self.db.execute("SELECT * FROM closure_events WHERE id=?",
                              (event_id,)).fetchone()
        if row is None:
            raise ValueError("unknown event_id")
        elapsed = 0.0
        try:
            start = datetime.fromisoformat(row["first_seen_closed_at"])
            now = datetime.fromisoformat(_iso(issued_at)) if issued_at else start
            elapsed = max((now - start).total_seconds() / 86400.0, 0.0)
        except ValueError:
            pass
        pred = self.predictor.predict(row["cause_group"], elapsed, runway_hours)
        cur = self.db.execute(
            "INSERT INTO closure_predictions(event_id,issued_at,cause_group,"
            "p50_total_days,p80_total_days,sample_size,label)"
            " VALUES(?,?,?,?,?,?,?)",
            (event_id, _iso(issued_at) if issued_at else row["first_seen_closed_at"],
             pred["cause_group"], pred["p50_total_days"], pred["p80_total_days"],
             pred["sample_size"], pred["label"]))
        self.db.commit()
        return {"prediction_id": cur.lastrowid, **pred}

    def _score_event(self, event_id, actual_days, scored_at):
        rows = self.db.execute(
            "SELECT * FROM closure_predictions WHERE event_id=?"
            " AND scored_at IS NULL", (event_id,)).fetchall()
        for r in rows:
            ape = abs(actual_days - r["p50_total_days"]) / actual_days
            self.db.execute(
                "UPDATE closure_predictions SET actual_duration_days=?,"
                "abs_pct_error=?,within_p80=?,scored_at=? WHERE id=?",
                (actual_days, round(ape, 4),
                 1 if actual_days <= r["p80_total_days"] else 0,
                 scored_at, r["id"]))

    def calibration(self):
        rows = self.db.execute(
            "SELECT * FROM closure_predictions WHERE scored_at IS NOT NULL"
        ).fetchall()
        if not rows:
            return {"scored_count": 0, "median_abs_pct_error": None,
                    "p80_coverage": None, "label": EARLY_ESTIMATE_LABEL,
                    "calibrated": False}
        apes = sorted(r["abs_pct_error"] for r in rows)
        return {
            "scored_count": len(rows),
            "median_abs_pct_error": round(statistics.median(apes), 4),
            "p80_coverage": round(
                sum(r["within_p80"] for r in rows) / len(rows), 4),
            "label": EARLY_ESTIMATE_LABEL, "calibrated": False,
        }

    def retrain_from_completed(self):
        """Refit predictor from reopened events; returns counts per group."""
        rows = self.db.execute(
            "SELECT cause_group,duration_days FROM closure_events"
            " WHERE status='reopened' AND duration_days>0").fetchall()
        durations = {g: list(SEED_DURATIONS_DAYS[g]) for g in GROUPS}
        for r in rows:
            durations[r["cause_group"]].append(r["duration_days"])
        self.predictor = ClosureDurationPredictor(durations)
        return {g: len(v) for g, v in durations.items()}

    def import_seed(self, path):
        seed = load_seed_csv(path)
        imported = 0
        for row in seed["rows"]:
            start = row.get("date_start") or "unknown"
            if start == "unknown":
                continue
            status = "reopened" if row["duration_days"] is not None else "open"
            end = row.get("date_end")
            cur = self.db.execute(
                "INSERT OR IGNORE INTO closure_events(source,external_id,road,"
                "segment,cause,cause_group,restriction_type,source_url,status,"
                "first_seen_closed_at,last_seen_closed_at,first_seen_open_at,"
                "duration_days) VALUES('seed_2025_2026',?,?,?,?,?,?,?,?,?,?,?,?)",
                (hashlib.sha256("|".join(str(row.get(k, "")) for k in
                 ("date_start", "road", "segment", "cause")).encode()
                 ).hexdigest()[:24],
                 row.get("road"), row.get("segment"), row.get("cause"),
                 row["cause_group"], row.get("restriction_type"),
                 row.get("source_url"), status, start, start,
                 end if end and end != "unknown" else None,
                 row["duration_days"]))
            imported += cur.rowcount
        self.db.commit()
        return {"row_count": seed["row_count"],
                "known_duration_count": seed["known_duration_count"],
                "imported": imported}

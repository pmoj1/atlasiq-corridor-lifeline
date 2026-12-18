"""Pilot fuel-data ingestion: CSV/manual readings -> validated runway inputs.

This is the P0 customer-data seam (chief-of-staff loop, 2026-12-18). It is
deliberately pure/stdlib and not yet wired to any HTTP route: per-user auth
and tenant isolation (P0-1) must land before pilot data touches a server.
Callers must attach tenant/user identity and persist an audit record
(see ``audit_record``) for every accepted import.

Canonical units only: litres, litres/hour, ISO-8601 timestamps with timezone.
No unit conversion is performed; ambiguous input is rejected with
plain-English, row-level errors a fuel manager can act on.
"""
import csv
import io
import math
from datetime import datetime, timezone

TEMPLATE_HEADER = [
    "site_id", "measured_at", "tank_capacity_l", "fuel_level_l",
    "burn_lph", "reserve_l", "next_delivery_at", "next_delivery_l",
    "delivery_confirmed",
]

TEMPLATE_EXAMPLE = (
    ",".join(TEMPLATE_HEADER) + "\n"
    "example-site,2026-12-19T06:00:00+08:00,500000,185000,4200,50000,"
    "2026-12-20T14:00:00+08:00,120000,yes\n"
)

_MAX_ROWS = 500
_MAX_BYTES = 1_000_000


def _num(row, field, errors, *, positive=False, required=True):
    raw = (row.get(field) or "").strip()
    if not raw:
        if required:
            errors.append(f"{field} is missing")
        return None
    try:
        value = float(raw.replace(",", ""))
    except ValueError:
        errors.append(f"{field} must be a number, got {raw!r}")
        return None
    if not math.isfinite(value) or value < 0 or (positive and value == 0):
        errors.append(f"{field} must be {'positive' if positive else 'zero or more'}")
        return None
    return value


def _timestamp(row, field, errors, *, required=True):
    raw = (row.get(field) or "").strip()
    if not raw:
        if required:
            errors.append(f"{field} is missing (use ISO format with timezone, e.g. 2026-12-19T06:00:00+08:00)")
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        errors.append(f"{field} is not a valid ISO timestamp: {raw!r}")
        return None
    if parsed.tzinfo is None:
        errors.append(f"{field} must include a timezone (e.g. +08:00 for Perth)")
        return None
    return parsed


def validate_reading(row):
    """Validate one reading dict. Returns (reading_or_None, [errors])."""
    if not isinstance(row, dict):
        return None, ["reading must be an object"]
    errors = []
    site_id = (row.get("site_id") or "").strip() if isinstance(row.get("site_id"), str) else ""
    if not site_id:
        errors.append("site_id is missing")
    else:
        if len(site_id) > 128 or any(ord(c) < 32 or ord(c) == 127 for c in site_id):
            errors.append("site_id must be 128 characters or fewer without control characters")
        if site_id[0] in ("=", "+", "-", "@"):
            errors.append("site_id cannot start with = + - or @ (spreadsheet formula safety)")
    measured_at = _timestamp(row, "measured_at", errors)
    capacity = _num(row, "tank_capacity_l", errors, positive=True)
    level = _num(row, "fuel_level_l", errors)
    burn = _num(row, "burn_lph", errors, positive=True)
    reserve = _num(row, "reserve_l", errors)
    delivery_at = _timestamp(row, "next_delivery_at", errors, required=False)
    delivery_l = _num(row, "next_delivery_l", errors, required=False)
    confirmed_raw = (row.get("delivery_confirmed") or "").strip().lower()
    confirmed = confirmed_raw in ("yes", "true", "1", "confirmed")
    if confirmed_raw and confirmed_raw not in ("yes", "no", "true", "false", "1", "0", "confirmed", "unconfirmed"):
        errors.append("delivery_confirmed must be yes or no")
    if capacity is not None and level is not None and level > capacity:
        errors.append("fuel_level_l cannot be more than tank_capacity_l")
    if capacity is not None and reserve is not None and reserve >= capacity:
        errors.append("reserve_l must be less than tank_capacity_l")
    if (delivery_at is None) != (delivery_l is None) and not errors:
        errors.append("next_delivery_at and next_delivery_l must be given together")
    if measured_at is not None and delivery_at is not None and delivery_at < measured_at:
        errors.append("next_delivery_at is before measured_at")
    if errors:
        return None, errors
    reading = {
        "site_id": site_id,
        "measured_at": measured_at.isoformat(),
        "tank_capacity_l": capacity,
        "fuel_level_l": level,
        "burn_lph": burn,
        "reserve_l": reserve,
        "next_delivery_at": delivery_at.isoformat() if delivery_at else None,
        "next_delivery_l": delivery_l,
        "delivery_confirmed": confirmed if delivery_at else False,
    }
    reading["runway"] = runway(reading)
    return reading, []


def runway(reading):
    """Hours until fuel hits reserve (and empty), from measured_at.

    Deterministic arithmetic on stated assumptions, not a prediction.
    A confirmed delivery before reserve is hit extends the runway;
    an unconfirmed delivery is reported but never counted.
    """
    level, burn, reserve = reading["fuel_level_l"], reading["burn_lph"], reading["reserve_l"]
    hours_to_reserve = max(0.0, (level - reserve) / burn)
    result = {
        "hours_to_reserve": round(hours_to_reserve, 2),
        "hours_to_empty": round(level / burn, 2),
        "already_below_reserve": level <= reserve,
        "assumptions": {
            "fuel_level_l": level, "burn_lph": burn, "reserve_l": reserve,
            "measured_at": reading["measured_at"],
            "confirmed_delivery_counted": False,
        },
    }
    if reading.get("next_delivery_at") and reading.get("delivery_confirmed"):
        measured = datetime.fromisoformat(reading["measured_at"])
        delivery = datetime.fromisoformat(reading["next_delivery_at"])
        delivery_in_h = (delivery - measured).total_seconds() / 3600
        level_at_delivery = level - burn * delivery_in_h
        if level_at_delivery > reserve:
            topped = min(reading["tank_capacity_l"], level_at_delivery + reading["next_delivery_l"])
            result["hours_to_reserve_with_confirmed_delivery"] = round(
                delivery_in_h + max(0.0, (topped - reserve) / burn), 2)
            result["assumptions"]["confirmed_delivery_counted"] = True
    return result


def parse_csv(text):
    """Parse CSV text. Returns (readings, row_errors) where row_errors is
    a list of {'row': n, 'errors': [...]}; valid rows are still returned."""
    if not isinstance(text, str) or not text.strip():
        return [], [{"row": 0, "errors": ["file is empty"]}]
    if len(text.encode("utf-8")) > _MAX_BYTES:
        return [], [{"row": 0, "errors": ["file is larger than 1 MB"]}]
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        return [], [{"row": 0, "errors": ["no header row found"]}]
    header = [(h or "").strip() for h in reader.fieldnames]
    missing = [h for h in TEMPLATE_HEADER[:6] if h not in header]
    if missing:
        return [], [{"row": 1, "errors": [f"missing column(s): {', '.join(missing)} — use the AtlasIQ template"]}]
    readings, row_errors = [], []
    for index, raw in enumerate(reader, start=2):
        if index - 1 > _MAX_ROWS:
            row_errors.append({"row": index, "errors": [f"more than {_MAX_ROWS} rows; split the file"]})
            break
        if not any((v or "").strip() for v in raw.values() if isinstance(v, str)):
            continue
        row = {(k or "").strip(): (v or "") for k, v in raw.items() if k}
        reading, errors = validate_reading(row)
        if errors:
            row_errors.append({"row": index, "errors": errors})
        else:
            readings.append(reading)
    return readings, row_errors


def export_csv(readings):
    """Export validated readings back to the template CSV (data portability)."""
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=TEMPLATE_HEADER)
    writer.writeheader()
    for r in readings:
        writer.writerow({
            "site_id": r["site_id"], "measured_at": r["measured_at"],
            "tank_capacity_l": r["tank_capacity_l"], "fuel_level_l": r["fuel_level_l"],
            "burn_lph": r["burn_lph"], "reserve_l": r["reserve_l"],
            "next_delivery_at": r.get("next_delivery_at") or "",
            "next_delivery_l": r.get("next_delivery_l") if r.get("next_delivery_l") is not None else "",
            "delivery_confirmed": "yes" if r.get("delivery_confirmed") else "no",
        })
    return out.getvalue()


def audit_record(reading, *, actor, source, now=None):
    """Who/when/what for one accepted reading. Caller persists this with
    the tenant identity; actor must come from authenticated session, never
    from the uploaded file."""
    if not actor or not isinstance(actor, str):
        raise ValueError("actor (authenticated user) is required for audit")
    stamp = (now or datetime.now(timezone.utc)).isoformat()
    return {
        "site_id": reading["site_id"], "actor": actor, "source": source,
        "imported_at": stamp, "measured_at": reading["measured_at"],
        "fuel_level_l": reading["fuel_level_l"], "burn_lph": reading["burn_lph"],
        "reserve_l": reading["reserve_l"],
    }

"""Pilot fuel-data ingestion: CSV/manual readings -> validated runway inputs.

This is the P0 customer-data seam (chief-of-staff loop, 2026-12-18). It is
deliberately pure/stdlib: callers must enforce per-user authentication and
tenant isolation before pilot data touches a server.
Callers must attach tenant/user identity and persist an audit record
(see ``audit_record``) for every accepted import.

Canonical units only: litres, litres/hour, ISO-8601 timestamps with timezone.
No unit conversion is performed; ambiguous input is rejected with
plain-English, row-level errors a fuel manager can act on.
"""
import csv
import io
import math
import hashlib
import json
import re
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
_MAX_FIELD = 4096


def _text(row, field, errors):
    value = row.get(field)
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > _MAX_FIELD:
        errors.append(f"{field} must be text of at most {_MAX_FIELD} characters")
        return ""
    try:
        value.encode("utf-8")
    except UnicodeError:
        errors.append(f"{field} must be valid UTF-8 text")
        return ""
    return value.strip()


def _num(row, field, errors, *, positive=False, required=True):
    value = row.get(field)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        # Reject beyond float range before decimal conversion. A direct Python
        # caller can supply integers exceeding the interpreter's str(int) limit.
        if isinstance(value, int) and value.bit_length() > 1024:
            errors.append(f"{field} must be a finite number")
            return None
        raw = str(value)
    else:
        raw = _text(row, field, errors)
    if not raw:
        if required:
            errors.append(f"{field} is missing")
        return None
    try:
        # Do not silently turn ambiguous separators such as '1,2' into 12.
        if "," in raw and not re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", raw):
            raise ValueError
        value = float(raw.replace(",", ""))
    except (ValueError, OverflowError):
        errors.append(f"{field} must be a number")
        return None
    if not math.isfinite(value) or value < 0 or (positive and value == 0):
        errors.append(f"{field} must be {'positive' if positive else 'zero or more'}")
        return None
    return value


def _timestamp(row, field, errors, *, required=True):
    raw = _text(row, field, errors)
    if not raw:
        if required:
            errors.append(f"{field} is missing (use ISO format with timezone, e.g. 2026-12-19T06:00:00+08:00)")
        return None
    try:
        if "T" not in raw:
            raise ValueError
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        errors.append(f"{field} is not a valid ISO timestamp")
        return None
    if parsed.tzinfo is None:
        errors.append(f"{field} must include a timezone (e.g. +08:00 for Perth)")
        return None
    try:
        parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        errors.append(f"{field} is outside the supported UTC date range")
        return None
    return parsed


def validate_reading(row):
    """Validate one reading dict. Returns (reading_or_None, [errors])."""
    if not isinstance(row, dict):
        return None, ["reading must be an object"]
    errors = []
    site_id = _text(row, "site_id", errors)
    if not site_id:
        errors.append("site_id is missing")
    elif (len(site_id) > 128 or site_id[0] in "=+-@'"
          or any(ord(c) < 32 or ord(c) == 127 for c in site_id)):
        errors.append("site_id must be at most 128 characters without formula prefixes or control characters")
    measured_at = _timestamp(row, "measured_at", errors)
    capacity = _num(row, "tank_capacity_l", errors, positive=True)
    level = _num(row, "fuel_level_l", errors)
    burn = _num(row, "burn_lph", errors, positive=True)
    reserve = _num(row, "reserve_l", errors)
    delivery_at = _timestamp(row, "next_delivery_at", errors, required=False)
    delivery_l = _num(row, "next_delivery_l", errors, required=False)
    confirmed_value = row.get("delivery_confirmed")
    confirmed_raw = (("yes" if confirmed_value else "no") if isinstance(confirmed_value, bool)
                     else _text(row, "delivery_confirmed", errors).lower())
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
    try:
        reading["runway"] = runway(reading)
        if not all(math.isfinite(v) for k, v in reading["runway"].items()
                   if k.startswith("hours_")):
            raise ValueError
    except (ValueError, OverflowError, ZeroDivisionError):
        return None, ["reading produces an out-of-range runway; check quantities and burn_lph"]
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
            topped = level_at_delivery + min(
                reading["tank_capacity_l"] - level_at_delivery, reading["next_delivery_l"])
            result["hours_to_reserve_with_confirmed_delivery"] = round(
                delivery_in_h + max(0.0, (topped - reserve) / burn), 2)
            result["assumptions"]["confirmed_delivery_counted"] = True
    return result


def parse_csv(text):
    """Parse CSV text. Returns (readings, row_errors) where row_errors is
    a list of {'row': n, 'errors': [...]}; valid rows are still returned."""
    if not isinstance(text, str) or not text.strip():
        return [], [{"row": 0, "errors": ["file is empty"]}]
    try:
        size = len(text.encode("utf-8"))
    except UnicodeError:
        return [], [{"row": 0, "errors": ["file must be valid UTF-8 text"]}]
    if size > _MAX_BYTES:
        return [], [{"row": 0, "errors": ["file is larger than 1 MB"]}]
    reader = csv.reader(io.StringIO(text.lstrip("\ufeff"), newline=""), strict=True)
    try:
        fields = next(reader, None)
    except csv.Error:
        return [], [{"row": 1, "errors": ["malformed CSV header"]}]
    if fields is None:
        return [], [{"row": 0, "errors": ["no header row found"]}]
    header = [h.strip() for h in fields]
    if len(header) != len(set(header)) or "" in header:
        return [], [{"row": 1, "errors": ["duplicate or empty column names"]}]
    missing = [h for h in TEMPLATE_HEADER[:6] if h not in header]
    if missing:
        return [], [{"row": 1, "errors": [f"missing column(s): {', '.join(missing)} — use the AtlasIQ template"]}]
    if any(h not in TEMPLATE_HEADER for h in header):
        return [], [{"row": 1, "errors": ["unknown column(s) — use the AtlasIQ template"]}]
    readings, row_errors, seen = [], [], set()
    index = 1
    while True:
        index = reader.line_num + 1
        try:
            raw = next(reader)
        except StopIteration:
            break
        except csv.Error:
            row_errors.append({"row": index, "errors": ["malformed CSV row or field too large"]})
            break  # Record boundaries are no longer trustworthy.
        if index - 1 > _MAX_ROWS:
            row_errors.append({"row": index, "errors": [f"more than {_MAX_ROWS} rows; split the file"]})
            break
        if not any(v.strip() for v in raw):
            continue
        if len(raw) != len(header):
            row_errors.append({"row": index, "errors": ["row has a different number of fields than the header"]})
            continue
        row = dict(zip(header, raw))
        reading, errors = validate_reading(row)
        if reading:
            key = (reading["site_id"], datetime.fromisoformat(
                reading["measured_at"]).astimezone(timezone.utc))
            if key in seen:
                errors = ["duplicate site_id and measured_at in file"]
            else:
                seen.add(key)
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
            "site_id": _spreadsheet_safe(r["site_id"]), "measured_at": r["measured_at"],
            "tank_capacity_l": r["tank_capacity_l"], "fuel_level_l": r["fuel_level_l"],
            "burn_lph": r["burn_lph"], "reserve_l": r["reserve_l"],
            "next_delivery_at": r.get("next_delivery_at") or "",
            "next_delivery_l": r.get("next_delivery_l") if r.get("next_delivery_l") is not None else "",
            "delivery_confirmed": "yes" if r.get("delivery_confirmed") else "no",
        })
    return out.getvalue()


def _spreadsheet_safe(value):
    text = str(value)
    if text.lstrip()[:1] in ("=", "+", "-", "@") or any(c in text for c in "\t\r\n"):
        return "'" + text
    return text


def audit_record(reading, *, actor, source, now=None):
    """Who/when/what for one accepted reading. Caller persists this with
    the tenant identity; actor must come from authenticated session, never
    from the uploaded file."""
    if not actor or not isinstance(actor, str):
        raise ValueError("actor (authenticated user) is required for audit")
    if source not in ("csv", "manual"):
        raise ValueError("source must be csv or manual")
    instant = now if now is not None else datetime.now(timezone.utc)
    if not isinstance(instant, datetime) or instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError("audit time must include a timezone")
    stamp = instant.astimezone(timezone.utc).isoformat()
    snapshot = {key: reading.get(key) for key in TEMPLATE_HEADER}
    return {
        "site_id": reading["site_id"], "actor": actor, "source": source,
        "imported_at": stamp, "measured_at": reading["measured_at"],
        "fuel_level_l": reading["fuel_level_l"], "burn_lph": reading["burn_lph"],
        "reserve_l": reading["reserve_l"],
        "reading": snapshot,
        "reading_sha256": hashlib.sha256(json.dumps(
            snapshot, sort_keys=True, allow_nan=False).encode()).hexdigest(),
    }

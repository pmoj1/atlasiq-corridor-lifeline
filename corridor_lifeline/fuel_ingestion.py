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
import unicodedata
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
        # Do not silently turn ambiguous separators such as '1,2' or '1_000'
        # into numbers.
        if "_" in raw:
            raise ValueError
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
        computed = runway(reading)
        if computed.get("unknown") or not all(
                isinstance(v, (int, float)) and not isinstance(v, bool)
                and math.isfinite(v)
                for k, v in computed.items() if k.startswith("hours_")):
            raise ValueError
        reading["runway"] = computed
    except (ValueError, OverflowError, ZeroDivisionError, TypeError):
        return None, ["reading produces an out-of-range runway; check quantities and burn_lph"]
    return reading, []


def _finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _confirmed_flag(value):
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        token = value.strip().lower()
        if token in ("yes", "true", "1", "confirmed"):
            return True
        if token in ("", "no", "false", "0", "unconfirmed"):
            return False
    return None


def _unknown_runway(reading, reason):
    source = reading if isinstance(reading, dict) else {}
    measured_at = source.get("measured_at")
    return {
        "hours_to_reserve": None,
        "hours_to_empty": None,
        "already_below_reserve": None,
        "unknown": True,
        "reason": reason,
        "assumptions": {
            # Keep unknown/degraded payloads strict-JSON safe: non-finite or
            # non-numeric raw values never leak NaN/Infinity into assumptions.
            "fuel_level_l": _finite_number(source.get("fuel_level_l")),
            "burn_lph": _finite_number(source.get("burn_lph")),
            "reserve_l": _finite_number(source.get("reserve_l")),
            "measured_at": measured_at if isinstance(measured_at, str) else None,
            "confirmed_delivery_counted": False,
        },
    }


def runway(reading):
    """Hours until fuel hits reserve (and empty), from measured_at.

    Deterministic arithmetic on stated assumptions, not a prediction.
    A confirmed delivery before reserve is hit extends the runway;
    an unconfirmed delivery is reported but never counted. Missing or invalid
    inputs return explicit unknown (None) values rather than raising or
    inventing a number.
    """
    if not isinstance(reading, dict):
        return _unknown_runway(reading, "reading must be an object")
    level = _finite_number(reading.get("fuel_level_l"))
    burn = _finite_number(reading.get("burn_lph"))
    reserve = _finite_number(reading.get("reserve_l"))
    capacity = _finite_number(reading.get("tank_capacity_l"))
    measured_raw = reading.get("measured_at")
    try:
        if not isinstance(measured_raw, str) or "T" not in measured_raw:
            raise ValueError
        measured = datetime.fromisoformat(measured_raw.replace("Z", "+00:00"))
        if measured.tzinfo is None or measured.utcoffset() is None:
            raise ValueError
        measured.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError, AttributeError):
        measured = None
    if level is None or burn is None or reserve is None or measured is None:
        return _unknown_runway(reading, "reading is missing a required finite value or timestamp")
    if level < 0 or reserve < 0:
        return _unknown_runway(reading, "fuel_level_l and reserve_l must be zero or more")
    if burn <= 0:
        return _unknown_runway(reading, "burn_lph must be positive")
    if capacity is not None and (capacity <= 0 or reserve >= capacity or level > capacity):
        return _unknown_runway(reading, "tank capacity and reserve bounds are invalid")
    confirmed = _confirmed_flag(reading.get("delivery_confirmed"))
    if confirmed is None:
        return _unknown_runway(reading, "delivery_confirmed must be yes or no")
    delivery = None
    delivery_l = None
    if confirmed:
        if capacity is None:
            return _unknown_runway(reading, "confirmed delivery requires tank_capacity_l")
        delivery_at = reading.get("next_delivery_at")
        delivery_l = _finite_number(reading.get("next_delivery_l"))
        try:
            if not isinstance(delivery_at, str) or "T" not in delivery_at:
                raise ValueError
            delivery = datetime.fromisoformat(delivery_at.replace("Z", "+00:00"))
            if delivery.tzinfo is None or delivery.utcoffset() is None:
                raise ValueError
            delivery.astimezone(timezone.utc)
        except (ValueError, TypeError, OverflowError, AttributeError):
            return _unknown_runway(reading, "confirmed delivery timestamp is missing or invalid")
        if delivery_l is None or delivery_l < 0:
            return _unknown_runway(reading, "confirmed delivery quantity is missing or invalid")
        if delivery < measured:
            return _unknown_runway(reading, "confirmed delivery is before measured_at")
    try:
        hours_to_reserve = max(0.0, (level - reserve) / burn)
        hours_to_empty = level / burn
        if not (math.isfinite(hours_to_reserve) and math.isfinite(hours_to_empty)):
            return _unknown_runway(reading, "runway calculation is out of range")
        result = {
            "hours_to_reserve": round(hours_to_reserve, 2),
            "hours_to_empty": round(hours_to_empty, 2),
            "already_below_reserve": level <= reserve,
            "assumptions": {
                "fuel_level_l": level, "burn_lph": burn, "reserve_l": reserve,
                "measured_at": measured_raw,
                "confirmed_delivery_counted": False,
            },
        }
        if confirmed:
            delivery_in_h = (delivery - measured).total_seconds() / 3600
            level_at_delivery = level - burn * delivery_in_h
            if level_at_delivery > reserve:
                topped = level_at_delivery + min(
                    capacity - level_at_delivery, delivery_l)
                extension = delivery_in_h + max(0.0, (topped - reserve) / burn)
                if not math.isfinite(extension):
                    return _unknown_runway(reading, "runway calculation is out of range")
                result["hours_to_reserve_with_confirmed_delivery"] = round(extension, 2)
                result["assumptions"]["confirmed_delivery_counted"] = True
        return result
    except (ValueError, OverflowError, ZeroDivisionError, TypeError):
        return _unknown_runway(reading, "runway calculation is out of range")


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
    data_rows = 0
    while True:
        index = reader.line_num + 1
        try:
            raw = next(reader)
        except StopIteration:
            break
        except csv.Error:
            row_errors.append({"row": index, "errors": ["malformed CSV row or field too large"]})
            break  # Record boundaries are no longer trustworthy.
        if not any(v.strip() for v in raw):
            continue
        data_rows += 1
        if data_rows > _MAX_ROWS:
            row_errors.append({"row": index, "errors": [f"more than {_MAX_ROWS} rows; split the file"]})
            break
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
    if data_rows == 0 and not row_errors:
        row_errors.append({"row": 1, "errors": ["file has no data rows — add at least one reading row"]})
    return readings, row_errors


def export_csv(readings):
    """Export validated readings back to the template CSV (data portability)."""
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=TEMPLATE_HEADER)
    writer.writeheader()
    def cell(value):
        return "" if value is None else _spreadsheet_safe(value)
    for r in readings:
        confirmed = _confirmed_flag(r.get("delivery_confirmed")) is True
        has_delivery = (r.get("next_delivery_at") not in (None, "")
                        and r.get("next_delivery_l") is not None)
        writer.writerow({
            "site_id": cell(r.get("site_id")), "measured_at": cell(r.get("measured_at")),
            "tank_capacity_l": cell(r.get("tank_capacity_l")),
            "fuel_level_l": cell(r.get("fuel_level_l")),
            "burn_lph": cell(r.get("burn_lph")), "reserve_l": cell(r.get("reserve_l")),
            "next_delivery_at": cell(r.get("next_delivery_at")),
            "next_delivery_l": cell(r.get("next_delivery_l")),
            "delivery_confirmed": "yes" if confirmed and has_delivery else "no",
        })
    return out.getvalue()


def _spreadsheet_safe(value):
    text = str(value)
    # Spreadsheet clients may ignore leading format/control/whitespace prefixes
    # (BOM, zero-width marks, tabs/CR, NBSP, C0/C1 controls) when deciding whether
    # a cell starts a formula. Inspect the first visible character after those
    # prefixes, but preserve the original value after the neutralizing apostrophe.
    probe = 0
    while probe < len(text) and (
            text[probe].isspace()
            or unicodedata.category(text[probe]) in ("Cc", "Cf")):
        probe += 1
    visible = text[probe:]
    if visible[:1] in ("=", "+", "-", "@") or any(c in text for c in "\t\r\n"):
        return "'" + text
    return text


def audit_record(reading, *, actor, source, now=None):
    """Who/when/what for one accepted reading. Caller persists this with
    the tenant identity; actor must come from authenticated session, never
    from the uploaded file."""
    if not isinstance(actor, str) or not actor.strip():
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

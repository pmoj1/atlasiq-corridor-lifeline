"""Deterministic runway-first options from one pilot fuel reading.

Pure stdlib arithmetic on the stored reading: fuel level, burn, reserve, tank
capacity, next delivery and the confirmed flag. No supplier names, prices,
costs, lead times or feasibility claims are invented. Every option states its
assumptions and the data still needed, and carries the constant
``COST_FEASIBILITY_NOTE`` wherever cost/feasibility is unknown.

Option types:
  * do_nothing — baseline hours to reserve and reserve-breach time.
  * bring_delivery_forward — move the reading's next delivery earlier by
    ``delivery_advance_hours``; reports the latest safe arrival time
    (baseline breach time minus ``safety_buffer_hours``).
  * emergency_topup — add ``topup_litres`` litres at measurement (or, when
    omitted, the litres needed to reach ``target_runway_hours``), checked
    against tank headroom; also reports litres needed for the target.
  * reduce_burn — reduce burn by ``burn_reduction_pct`` percent (operational
    curtailment framing; no production, saving or cost claim).
  * combined_delivery_and_burn_reduction — brought-forward delivery plus burn
    reduction when both inputs are present and composable.

This is decision-support arithmetic, not a prediction, dispatch instruction
or feasibility/cost assessment. Callers must keep tenant isolation and auth
at the HTTP layer.
"""
from datetime import datetime, timedelta, timezone
import math
import re

from . import fuel_ingestion

COST_FEASIBILITY_NOTE = "cost/feasibility not modelled — operator to confirm"
CLOSURE_TIMING_NOTE = (
    "Corridor/road closure status, route availability and actual transport "
    "timing are not modelled; delivery timing is conditional on "
    "supplier/transporter confirmation"
)
CLOSURE_TIMING_NEEDED = (
    "Confirm corridor/road closure status, route availability and delivery "
    "timing with the supplier/transporter (not modelled)"
)
ENGINE = "pilot_runway_options_v1"

# Bounded parameters accepted by GET /api/pilot/sites/{site_id}/runway.
# Defaults make every option computable from a complete reading without
# requiring query parameters.
PARAMETER_BOUNDS = {
    "delivery_advance_hours": {"default": 12.0, "min": 0.0, "max": 720.0},
    "safety_buffer_hours": {"default": 6.0, "min": 0.0, "max": 168.0},
    "target_runway_hours": {"default": 48.0, "min": 1.0, "max": 8760.0},
    "burn_reduction_pct": {"default": 20.0, "min": 1.0, "max": 90.0},
    "topup_litres": {"default": None, "min": 1.0, "max": 10_000_000.0},
}
_NUMBER_RE = re.compile(r"^\d+(?:\.\d+)?$")


class OptionsParameterError(ValueError):
    """Invalid options query parameter; message is static and never echoes input."""


def _format_bound(value):
    if float(value).is_integer():
        return str(int(value))
    return f"{value:g}"


def parse_options_query(query):
    """Parse bounded options parameters from a parse_qs-style query dict.

    Accepts one unsigned ASCII decimal per parameter (no sign, whitespace,
    exponent, duplicate or blank). Raises ``OptionsParameterError`` with a
    static generic message; callers return a 422 error envelope without
    echoing the raw value. Returns a normalised parameter dict including
    ``topup_litres_supplied``.
    """
    if query is None:
        query = {}
    result = {}
    for name, bounds in PARAMETER_BOUNDS.items():
        values = query.get(name)
        if values is None:
            result[name] = bounds["default"]
            continue
        if not isinstance(values, list) or len(values) != 1:
            raise OptionsParameterError(_invalid_message(name, bounds))
        raw = values[0]
        if (not isinstance(raw, str) or not raw or len(raw) > 24
                or not raw.isascii() or not _NUMBER_RE.match(raw)):
            raise OptionsParameterError(_invalid_message(name, bounds))
        try:
            value = float(raw)
        except (ValueError, OverflowError):
            raise OptionsParameterError(_invalid_message(name, bounds)) from None
        if (not math.isfinite(value)
                or value < bounds["min"] or value > bounds["max"]):
            raise OptionsParameterError(_invalid_message(name, bounds))
        result[name] = value
    result["topup_litres_supplied"] = query.get("topup_litres") is not None
    # Keep only public parameter keys in the final parameter dict.
    return result


def _invalid_message(name, bounds):
    return (f"Invalid {name}; use a number from "
            f"{_format_bound(bounds['min'])} to {_format_bound(bounds['max'])}")


def _validated_parameters(parameters):
    """Validate a direct parameter dict (used by unit callers and the server)."""
    if parameters is None:
        parameters = {}
    result = {}
    for name, bounds in PARAMETER_BOUNDS.items():
        value = parameters.get(name, bounds["default"])
        if value is None and name == "topup_litres" and not parameters.get("topup_litres_supplied", False):
            result[name] = None
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise OptionsParameterError(_invalid_message(name, bounds))
        value = float(value)
        if (not math.isfinite(value)
                or value < bounds["min"] or value > bounds["max"]):
            raise OptionsParameterError(_invalid_message(name, bounds))
        result[name] = value
    result["topup_litres_supplied"] = bool(
        parameters.get("topup_litres_supplied", parameters.get("topup_litres") is not None))
    return result


def _finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _parse_iso(value):
    if not isinstance(value, str) or not value.strip() or "T" not in value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    try:
        parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None
    return parsed


def _iso_utc(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _round(value):
    return round(float(value), 2)


def _fmt_hours(value):
    return f"{float(value):.1f}"


def _fmt_number(value):
    value = float(value)
    if value.is_integer():
        return str(int(value))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _breach_iso(measured_dt, hours):
    if measured_dt is None or hours is None or not math.isfinite(hours):
        return None
    try:
        return _iso_utc(measured_dt + timedelta(hours=float(hours)))
    except (OverflowError, ValueError):
        return None


def _confirmed_flag(value):
    if value is True:
        return True
    if isinstance(value, str) and value.strip().lower() in ("yes", "true", "1", "confirmed"):
        return True
    return False


def _delivery_details(reading, measured_dt):
    """Return (available, arrival_hours_from_measurement, litres, confirmed)."""
    delivery_dt = _parse_iso(reading.get("next_delivery_at"))
    delivery_l = _finite(reading.get("next_delivery_l"))
    if delivery_dt is None or delivery_l is None or delivery_l < 0 or measured_dt is None:
        return False, None, None, _confirmed_flag(reading.get("delivery_confirmed"))
    if delivery_dt < measured_dt:
        return False, None, None, _confirmed_flag(reading.get("delivery_confirmed"))
    hours = (delivery_dt - measured_dt).total_seconds() / 3600.0
    if not math.isfinite(hours):
        return False, None, None, _confirmed_flag(reading.get("delivery_confirmed"))
    return True, hours, delivery_l, _confirmed_flag(reading.get("delivery_confirmed"))


def _base_assumptions(reading, stale, future_clock_skew):
    level = _finite(reading.get("fuel_level_l"))
    burn = _finite(reading.get("burn_lph"))
    reserve = _finite(reading.get("reserve_l"))
    capacity = _finite(reading.get("tank_capacity_l"))
    measured = reading.get("measured_at")
    items = [
        f"Measured stock {_fmt_number(level)} L at {measured}",
        f"Supplied constant burn {_fmt_number(burn)} L/h from measured_at",
        f"Minimum reserve {_fmt_number(reserve)} L",
        "Tank capacity is not needed for this option" if capacity is None
        else f"Tank capacity {_fmt_number(capacity)} L",
        "Deterministic arithmetic from the reading, not a prediction or operational instruction",
    ]
    if future_clock_skew:
        items.append("Reading timestamp is in the future; verify the timestamp before relying on it")
    elif stale:
        items.append("Reading is stale (>24 h old); calculations use measured_at, not the current clock")
    return items


def _freshness_data_needed(stale, future_clock_skew):
    if future_clock_skew:
        return ["Verify the reading timestamp and add a current reading"]
    if stale:
        return ["Reading is stale (>24 h old): add a newer reading to confirm current stock"]
    return []


def _option_base(option_id, label, summary):
    return {
        "id": option_id,
        "label": label,
        "available": False,
        "status": "unavailable",
        "summary": summary,
        "hours_to_reserve": None,
        "hours_gained": None,
        "new_reserve_breach_at": None,
        "cost_feasibility": COST_FEASIBILITY_NOTE,
        "assumptions": [],
        "data_still_needed": [],
    }


def build_runway_options(reading, *, stale=False, future_clock_skew=False, parameters=None):
    """Compute headline + deterministic options for one reading.

    Returns ``{"headline": str, "options": dict}``. ``stale`` and
    ``future_clock_skew`` come from the runway route's freshness check and are
    reflected in the headline and option notes. Never raises for malformed
    readings: unavailable arithmetic returns an explicit unknown result.
    """
    params = _validated_parameters(parameters)
    # Options parameters echoed in the response omit the internal supplied flag.
    public_params = {name: params[name] for name in PARAMETER_BOUNDS}
    runway = fuel_ingestion.runway(reading if isinstance(reading, dict) else {})
    measured_raw = reading.get("measured_at") if isinstance(reading, dict) else None
    measured_dt = _parse_iso(measured_raw)
    measured_label = measured_raw if isinstance(measured_raw, str) and measured_raw.strip() else "unavailable"

    def unknown_result(reason):
        headline = (f"Fuel runway unavailable from reading at {measured_label}: {reason}. "
                    "Options: none can be computed until the reading is corrected.")
        return {
            "headline": headline,
            "options": {
                "engine": ENGINE,
                "unknown": True,
                "reason": reason,
                "parameters": public_params,
                "reading": {
                    "measured_at": measured_raw,
                    "stale": bool(stale or future_clock_skew),
                    "future_clock_skew": bool(future_clock_skew),
                },
                "cost_feasibility_note": COST_FEASIBILITY_NOTE,
                "items": [],
            },
        }

    if not isinstance(reading, dict):
        return unknown_result("reading must be an object")
    if runway.get("unknown"):
        return unknown_result(str(runway.get("reason") or "reading is invalid for runway arithmetic"))
    level = _finite(reading.get("fuel_level_l"))
    burn = _finite(reading.get("burn_lph"))
    reserve = _finite(reading.get("reserve_l"))
    capacity = _finite(reading.get("tank_capacity_l"))
    if (level is None or burn is None or reserve is None or burn <= 0
            or level < 0 or reserve < 0 or measured_dt is None):
        return unknown_result("reading is missing a required finite value or timestamp")
    if capacity is None or capacity <= 0 or reserve >= capacity or level > capacity:
        # Runway can still be known without capacity, but options need capacity
        # for delivery/top-up checks; keep the same explicit unknown contract.
        if capacity is None:
            return unknown_result("tank_capacity_l is required to capacity-check options")
        return unknown_result("tank capacity and reserve bounds are invalid")

    already_below = bool(runway.get("already_below_reserve"))
    baseline_raw = 0.0 if already_below else max(0.0, (level - reserve) / burn)
    baseline = _round(baseline_raw)
    baseline_breach_iso = _breach_iso(measured_dt, baseline_raw)
    headroom = capacity - level
    if not math.isfinite(headroom) or headroom < 0:
        headroom = 0.0

    shared_assumptions = _base_assumptions(reading, stale, future_clock_skew)
    freshness_needed = _freshness_data_needed(stale, future_clock_skew)
    delivery_available, scheduled_hours, delivery_l, delivery_confirmed = _delivery_details(
        reading, measured_dt)
    advance_hours = params["delivery_advance_hours"]
    buffer_hours = params["safety_buffer_hours"]
    burn_pct = params["burn_reduction_pct"]
    target_hours = params["target_runway_hours"]
    latest_safe_raw = baseline_raw - buffer_hours
    latest_safe_iso = _breach_iso(measured_dt, latest_safe_raw)
    latest_safe = _round(latest_safe_raw)

    items = []

    # (a) Do nothing — baseline breach time.
    do_nothing = _option_base(
        "do_nothing", "Do nothing", "")
    do_nothing.update({
        "available": True,
        "status": "modelled",
        "hours_to_reserve": baseline,
        "hours_gained": 0.0,
        "new_reserve_breach_at": baseline_breach_iso,
        "assumptions": list(shared_assumptions),
        "data_still_needed": list(freshness_needed) or [
            "None for this baseline; verify reading inputs and assumptions with the site team"],
    })
    if already_below:
        do_nothing["summary"] = (
            "do nothing: at or below reserve at measurement (0.0 h to reserve)")
    else:
        do_nothing["summary"] = (
            f"do nothing: reserve breach in {_fmt_hours(baseline)} h from measurement")
    items.append(do_nothing)

    # (b) Bring the reading's next delivery forward by X hours.
    bring = _option_base(
        "bring_delivery_forward",
        f"Bring next delivery forward by {_fmt_number(advance_hours)} h", "")
    bring["latest_safe_arrival_at"] = latest_safe_iso
    bring["latest_safe_arrival_hours"] = latest_safe
    bring["latest_safe_arrival_already_passed"] = bool(latest_safe_raw < 0)
    bring["assumptions"] = list(shared_assumptions) + [
        "Existing runway policy: a scheduled delivery only extends runway when projected "
        "stock at arrival is still strictly above reserve; delivery quantity is capped by tank capacity",
        f"Latest safe arrival = baseline reserve-breach time minus {_fmt_number(buffer_hours)} h safety buffer "
        "(operator risk buffer; not a transport guarantee)",
        CLOSURE_TIMING_NOTE,
    ]
    bring["data_still_needed"] = list(freshness_needed) + [
        COST_FEASIBILITY_NOTE, CLOSURE_TIMING_NEEDED]
    if not delivery_available:
        bring["status"] = "unavailable_missing_delivery"
        bring["summary"] = (
            "bring delivery forward: not modelled — next delivery time/quantity not supplied in reading")
        bring["data_still_needed"].extend([
            "Add next_delivery_at and next_delivery_l to the reading to model this option",
            "Confirm with the supplier/transporter whether an earlier delivery is possible "
            f"({COST_FEASIBILITY_NOTE})",
        ])
    else:
        arrival_raw = max(0.0, scheduled_hours - advance_hours)
        clamped = scheduled_hours - advance_hours < 0
        level_at_arrival = level - burn * arrival_raw
        delivery_effect = False
        if level_at_arrival > reserve:
            topped = level_at_arrival + min(capacity - level_at_arrival, delivery_l)
            new_raw = arrival_raw + max(0.0, (topped - reserve) / burn)
            delivery_effect = new_raw > baseline_raw
        else:
            new_raw = baseline_raw
        if not math.isfinite(new_raw):
            bring["status"] = "out_of_range"
            bring["summary"] = "bring delivery forward: calculation out of range for these inputs"
        else:
            bring.update({
                "available": True,
                "status": "modelled",
                "hours_to_reserve": _round(new_raw),
                "hours_gained": _round(new_raw - baseline_raw),
                "new_reserve_breach_at": _breach_iso(measured_dt, new_raw),
                "delivery_confirmed": delivery_confirmed,
                "conditional_on_unconfirmed_delivery": not delivery_confirmed,
                "scheduled_delivery_hours": _round(scheduled_hours),
                "modelled_arrival_hours": _round(arrival_raw),
                "modelled_arrival_at": _breach_iso(measured_dt, arrival_raw),
                "delivery_litres": _round(delivery_l),
                "delivery_effect_applied": delivery_effect,
                "assumptions": bring["assumptions"] + [
                    f"Delivery arrives {_fmt_number(_round(arrival_raw))} h after measured_at "
                    f"(scheduled {_fmt_number(_round(scheduled_hours))} h minus advance "
                    f"{_fmt_number(advance_hours)} h)"
                    + ("; clamped to measured_at because a delivery cannot arrive before measurement"
                       if clamped else ""),
                    f"Delivery quantity {_fmt_number(delivery_l)} L from the reading, capacity-capped at arrival",
                    ("Delivery flagged confirmed in the reading (an input flag, not independently verified)"
                     if delivery_confirmed else
                     "Delivery flagged UNCONFIRMED in the reading; result is conditional on it actually arriving"),
                ],
            })
            if delivery_confirmed:
                bring["data_still_needed"].append(
                    "Confirm the earlier arrival time and quantity with the supplier/transporter")
            else:
                bring["data_still_needed"].extend([
                    "Confirm the unconfirmed delivery will actually arrive at the modelled time and quantity",
                    "Re-save the reading with delivery_confirmed=yes only once the supplier confirms",
                ])
            if not delivery_effect:
                if already_below:
                    bring["summary"] = (
                        "bring delivery forward: no effect — fuel is already at/below reserve at measurement "
                        "(existing runway policy does not count a delivery at/below reserve; see emergency top-up)")
                elif arrival_raw >= baseline_raw:
                    bring["summary"] = (
                        f"bring delivery forward {_fmt_number(advance_hours)} h: +0.0 h — "
                        f"arrival at {_fmt_number(_round(arrival_raw))} h is at/after the "
                        f"{_fmt_hours(baseline)} h reserve breach")
                else:
                    bring["summary"] = (
                        f"bring delivery forward {_fmt_number(advance_hours)} h: +0.0 h — "
                        "delivery quantity does not extend the reserve breach")
            else:
                confirm_text = "" if delivery_confirmed else " (unconfirmed delivery, conditional)"
                bring["summary"] = (
                    f"bring delivery forward {_fmt_number(advance_hours)} h: reserve breach "
                    f"{_fmt_hours(_round(new_raw))} h (+{_fmt_hours(max(0.0, new_raw - baseline_raw))} h); "
                    f"latest safe arrival {_fmt_hours(latest_safe)} h{confirm_text}")
    items.append(bring)

    # (c) Emergency / top-up delivery of Y litres at measurement.
    topup = _option_base(
        "emergency_topup", "Emergency / top-up delivery", "")
    target_litres_raw = max(0.0, reserve + burn * target_hours - level)
    target_finite = math.isfinite(target_litres_raw)
    if params["topup_litres_supplied"]:
        litres_raw = params["topup_litres"]
        litres_source = "provided"
    else:
        litres_raw = target_litres_raw if target_finite else None
        litres_source = "computed_for_target"
    topup.update({
        "litres_source": litres_source,
        "target_runway_hours": _round(target_hours),
        "capacity_headroom_l": _round(headroom),
        "assumptions": list(shared_assumptions) + [
            "Top-up is assumed added at measured_at (no delivery lead time, transport cost or "
            "supplier availability modelled)",
            f"Target runway for the litres-needed calculation is {_fmt_number(target_hours)} h from measured_at",
            "Top-up is capped by tank headroom (tank_capacity_l minus fuel_level_l)",
        ],
        "data_still_needed": list(freshness_needed) + [
            "Confirm a supplier, price and delivery lead time for the top-up "
            f"({COST_FEASIBILITY_NOTE})",
            "Operator to confirm receiving/transfer capacity and operational timing",
        ],
    })
    if litres_raw is not None:
        topup.update({
            "litres": _round(litres_raw),
            "fits_capacity": bool(litres_raw <= headroom + 1e-9),
            "excess_litres": _round(max(0.0, litres_raw - headroom)),
        })
    if target_finite:
        topup.update({
            "litres_needed_for_target": _round(target_litres_raw),
            "target_already_met": bool(target_litres_raw <= 0),
            "target_fits_capacity": bool(target_litres_raw <= headroom + 1e-9),
        })
        if not topup["target_fits_capacity"]:
            topup["data_still_needed"].append(
                f"Target {_fmt_number(target_hours)} h needs {_fmt_number(_round(target_litres_raw))} L, "
                f"exceeding tank headroom by {_fmt_number(_round(target_litres_raw - headroom))} L; "
                "split deliveries are not modelled")
    else:
        topup["data_still_needed"].append(
            f"Target {_fmt_number(target_hours)} h sizing exceeds tank headroom "
            f"{_fmt_number(_round(headroom))} L and the representable range; "
            "target litres not computed (not modelled)")
    if litres_raw is None:
        topup["available"] = False
        topup["status"] = "out_of_range"
        topup["summary"] = (
            f"top up: target {_fmt_number(target_hours)} h needs more litres than can be represented "
            f"and exceeds tank headroom {_fmt_number(_round(headroom))} L (not modelled)")
    elif litres_raw > headroom + 1e-9:
        topup["available"] = False
        topup["status"] = "capacity_exceeded"
        topup["summary"] = (
            f"top up {_fmt_number(_round(litres_raw))} L: "
            f"exceeds tank headroom {_fmt_number(_round(headroom))} L by "
            f"{_fmt_number(_round(litres_raw - headroom))} L (not modelled)")
        topup["data_still_needed"].append(
            "Requested top-up does not fit tank capacity; choose a smaller quantity or an "
            "alternative arrangement (not modelled)")
    else:
        new_raw = max(0.0, (level + litres_raw - reserve) / burn)
        if not math.isfinite(new_raw):
            topup["status"] = "out_of_range"
            topup["summary"] = "top up: calculation out of range for these inputs"
        else:
            topup.update({
                "available": True,
                "status": "modelled",
                "hours_to_reserve": _round(new_raw),
                "hours_gained": _round(new_raw - baseline_raw),
                "new_reserve_breach_at": _breach_iso(measured_dt, new_raw),
            })
            if litres_raw <= 0:
                topup["summary"] = (
                    f"top up 0 L: target {_fmt_number(target_hours)} h from measurement is already met")
            else:
                topup["summary"] = (
                    f"top up {_fmt_number(_round(litres_raw))} L: reserve breach "
                    f"{_fmt_hours(_round(new_raw))} h (+{_fmt_hours(max(0.0, new_raw - baseline_raw))} h)")
    items.append(topup)

    # (d) Reduce burn by Z% (operational curtailment framing).
    reduce_burn = _option_base(
        "reduce_burn", f"Reduce burn by {_fmt_number(burn_pct)}% (operational curtailment)", "")
    reduced_burn = burn * (1.0 - burn_pct / 100.0)
    reduced_baseline_raw = max(0.0, (level - reserve) / reduced_burn)
    reduce_burn.update({
        "burn_reduction_pct": _round(burn_pct),
        "modelled_burn_lph": _round(reduced_burn),
        "assumptions": list(shared_assumptions) + [
            f"Burn falls from {_fmt_number(burn)} L/h to {_fmt_number(_round(reduced_burn))} L/h "
            f"from measured_at ({_fmt_number(burn_pct)}% operational curtailment assumption)",
            "No production volume, schedule, cost or saving effect is modelled",
        ],
        "data_still_needed": list(freshness_needed) + [
            "Confirm operational curtailment is safe and achievable with the site operations team",
            "No production or saving impact modelled; operator to confirm "
            f"({COST_FEASIBILITY_NOTE})",
        ],
    })
    if not math.isfinite(reduced_baseline_raw):
        reduce_burn["available"] = False
        reduce_burn["status"] = "out_of_range"
        reduce_burn["summary"] = (
            f"reduce burn by {_fmt_number(burn_pct)}%: calculation out of range for these "
            "inputs (not modelled)")
        reduce_burn["data_still_needed"].append(
            "Reduced-burn runway exceeds the representable range for these inputs; not modelled")
    else:
        reduce_burn.update({
            "available": True,
            "status": "modelled",
            "hours_to_reserve": _round(reduced_baseline_raw),
            "hours_gained": _round(reduced_baseline_raw - baseline_raw),
            "new_reserve_breach_at": _breach_iso(measured_dt, reduced_baseline_raw),
        })
        if already_below:
            reduce_burn["summary"] = (
                f"reduce burn by {_fmt_number(burn_pct)}%: +0.0 h — fuel is already at/below reserve")
        else:
            reduce_burn["summary"] = (
                f"reduce burn by {_fmt_number(burn_pct)}%: reserve breach "
                f"{_fmt_hours(_round(reduced_baseline_raw))} h "
                f"(+{_fmt_hours(max(0.0, reduced_baseline_raw - baseline_raw))} h; "
                "curtailment, no savings modelled)")
    items.append(reduce_burn)

    # (e) Combined brought-forward delivery + burn reduction if composable.
    combined = _option_base(
        "combined_delivery_and_burn_reduction",
        f"Bring delivery forward {_fmt_number(advance_hours)} h + reduce burn {_fmt_number(burn_pct)}%", "")
    combined["assumptions"] = list(shared_assumptions) + [
        "Combines the bring-delivery-forward arrival time with the reduced-burn assumption",
        "Existing runway policy: delivery only extends runway when projected stock at arrival is above reserve",
        "No production, cost or saving effect is modelled",
        CLOSURE_TIMING_NOTE,
    ]
    combined["data_still_needed"] = list(freshness_needed) + [
        "Confirm delivery timing/quantity with the supplier/transporter and curtailment with operations",
        COST_FEASIBILITY_NOTE, CLOSURE_TIMING_NEEDED,
    ]
    if not delivery_available:
        combined["status"] = "unavailable_missing_delivery"
        combined["summary"] = (
            "combined delivery + burn reduction: not modelled — next delivery time/quantity not supplied in reading")
    else:
        arrival_raw = max(0.0, scheduled_hours - advance_hours)
        level_at_arrival = level - reduced_burn * arrival_raw
        delivery_effect = False
        if level_at_arrival > reserve:
            topped = level_at_arrival + min(capacity - level_at_arrival, delivery_l)
            new_raw = arrival_raw + max(0.0, (topped - reserve) / reduced_burn)
            delivery_effect = new_raw > reduced_baseline_raw
        else:
            new_raw = reduced_baseline_raw
        if not math.isfinite(new_raw) or not math.isfinite(reduced_baseline_raw):
            combined["status"] = "out_of_range"
            combined["summary"] = "combined option: calculation out of range for these inputs"
        else:
            combined.update({
                "available": True,
                "status": "modelled",
                "hours_to_reserve": _round(new_raw),
                "hours_gained": _round(new_raw - baseline_raw),
                "new_reserve_breach_at": _breach_iso(measured_dt, new_raw),
                "delivery_confirmed": delivery_confirmed,
                "conditional_on_unconfirmed_delivery": not delivery_confirmed,
                "modelled_arrival_hours": _round(arrival_raw),
                "modelled_arrival_at": _breach_iso(measured_dt, arrival_raw),
                "delivery_effect_applied": delivery_effect,
                "latest_safe_arrival_at": latest_safe_iso,
                "latest_safe_arrival_hours": latest_safe,
                "assumptions": combined["assumptions"] + [
                    f"Delivery arrives {_fmt_number(_round(arrival_raw))} h after measured_at "
                    f"with quantity {_fmt_number(delivery_l)} L, capacity-capped",
                    ("Delivery flagged confirmed in the reading (input flag, not independently verified)"
                     if delivery_confirmed else
                     "Delivery flagged UNCONFIRMED in the reading; result is conditional on it arriving"),
                ],
            })
            if not delivery_confirmed:
                combined["data_still_needed"].append(
                    "Confirm the unconfirmed delivery will actually arrive at the modelled time and quantity")
            if not delivery_effect:
                if already_below:
                    combined["summary"] = (
                        f"combined delivery + burn reduction {_fmt_number(burn_pct)}%: +0.0 h — "
                        "fuel is already at/below reserve and existing policy does not count the delivery")
                elif arrival_raw >= reduced_baseline_raw:
                    combined["summary"] = (
                        f"combined delivery forward {_fmt_number(advance_hours)} h + burn reduction "
                        f"{_fmt_number(burn_pct)}%: reserve breach {_fmt_hours(_round(reduced_baseline_raw))} h "
                        f"(+{_fmt_hours(max(0.0, reduced_baseline_raw - baseline_raw))} h) — "
                        "delivery arrives at/after the reduced-burn breach so only burn reduction applies")
                else:
                    combined["summary"] = (
                        f"combined delivery forward {_fmt_number(advance_hours)} h + burn reduction "
                        f"{_fmt_number(burn_pct)}%: reserve breach {_fmt_hours(_round(reduced_baseline_raw))} h "
                        f"(+{_fmt_hours(max(0.0, reduced_baseline_raw - baseline_raw))} h) — "
                        "delivery does not add runway beyond burn reduction")
            else:
                confirm_text = "" if delivery_confirmed else " (unconfirmed delivery, conditional)"
                combined["summary"] = (
                    f"combined delivery forward {_fmt_number(advance_hours)} h + burn reduction "
                    f"{_fmt_number(burn_pct)}%: reserve breach {_fmt_hours(_round(new_raw))} h "
                    f"(+{_fmt_hours(max(0.0, new_raw - baseline_raw))} h){confirm_text}")
    items.append(combined)

    # Headline: runway first, then the options.
    if already_below:
        lead = ("Fuel is at or below reserve (0.0 hours of fuel left before reserve) "
                f"from reading at {measured_label}")
    else:
        lead = (f"{_fmt_hours(baseline)} hours of fuel left before reserve "
                f"(from reading at {measured_label}")
    qualifiers = []
    if future_clock_skew:
        qualifiers.append("reading timestamp is in the future — verify the timestamp")
    elif stale:
        qualifiers.append("stale reading (>24 h old) — verify or add a newer reading")
    if qualifiers:
        if already_below:
            lead += "; " + "; ".join(qualifiers)
        else:
            lead += "; " + "; ".join(qualifiers) + ")"
    elif not already_below:
        lead += ")"
    option_text = "; ".join(item["summary"] for item in items)
    headline = f"{lead}. Options: {option_text}."

    options_payload = {
        "engine": ENGINE,
        "unknown": False,
        "parameters": public_params,
        "reading": {
            "measured_at": measured_raw,
            "stale": bool(stale or future_clock_skew),
            "future_clock_skew": bool(future_clock_skew),
        },
        "baseline": {
            "hours_to_reserve": baseline,
            "hours_to_empty": runway.get("hours_to_empty"),
            "already_below_reserve": already_below,
            "reserve_breach_at": baseline_breach_iso,
        },
        "cost_feasibility_note": COST_FEASIBILITY_NOTE,
        "items": items,
    }
    return {"headline": headline, "options": options_payload}

"""Tenant-scoped pilot usage threshold alert planning backend (A320, stdlib only).

Audit of existing code before adding this module (2026-12-21):
- ``corridor_lifeline/pilot_usage_metering.py`` (A307) records tenant-scoped
  ``api_calls``/``documents``/``exports`` counters and evaluates quota states
  (``ok``/``warning``/``exceeded``) via pure functions. It has no alert
  severity plan (warning/critical), no deduplication/cooldown state across
  evaluation ticks and no tenant-scoped alert transition output.
- ``corridor_lifeline/pilot_webhook_delivery.py`` (A310) and
  ``corridor_lifeline/pilot_event_outbox.py`` (A306) are delivery/outbox
  primitives; ``corridor_lifeline/alerts.py`` is a corridor email draft helper.
  None is a usage-alert evaluator. No ``pilot_usage_alerts`` module existed.
- This module is a NEW pure stdlib module and deliberately imports no other
  lane's new modules. It consumes A307-style inputs (counter mappings or
  mappings carrying a ``counters`` mapping, plus metric->limit mappings) and
  performs **no sending, delivery, network, email, webhook, provider, secret,
  spending or persistence actions**; it only returns deterministic evaluation,
  emitted/suppressed alert planning records and transition state for callers.

Public contract:
- ``evaluate_usage_thresholds(tenant_id, usage, limits=None, *, warning_percent=80,
  critical_percent=100, period_key=None)``: pure threshold evaluation over
  A307-style inputs. Limits are non-negative ints or ``None`` (unlimited);
  missing metrics default to zero (limits) / zero counters. ``warning`` is
  reached at ``used * 100 >= limit * warning_percent`` and ``critical`` at
  ``used * 100 >= limit * critical_percent`` (critical wins; ``limit == 0`` is
  critical as in A307's reached/exceeded rule). Returns per-metric states,
  remaining counts, worst state and candidate alert records.
- ``plan_alert_transitions(...)``: pure state transition over one tenant's
  local state. Deduplicates while the same threshold level remains active,
  emits escalation (warning -> critical) as a new level, retains per-level
  last-emitted times for cooldown suppression after recovery/re-entry, and
  resets active-level dedupe on a period-key change while preserving cooldown
  history. Only the requested tenant's state is accepted (tenant mismatch is
  refused); no wall clock is read — callers pass deterministic ``now`` numeric
  values and ``cooldown_seconds``.
- ``UsageAlertTracker``: optional in-memory tenant-keyed convenience state
  holder around the pure planner; each tenant's state is isolated, deep-copied
  and reset independently. It sends nothing.
"""
from __future__ import annotations

from collections.abc import Mapping
import copy
import math
import threading
from typing import Any

USAGE_METRICS = ("api_calls", "documents", "exports")
ALERT_LEVELS = ("warning", "critical")
STATUS_OK = "ok"
STATUS_WARNING = "warning"
STATUS_CRITICAL = "critical"
THRESHOLD_STATES = frozenset({STATUS_OK, STATUS_WARNING, STATUS_CRITICAL})
DEFAULT_WARNING_PERCENT = 80
DEFAULT_CRITICAL_PERCENT = 100
DEFAULT_LIMITS = {
    "api_calls": 1000,
    "documents": 100,
    "exports": 100,
}
ALERT_KIND = "usage_threshold_alert"
MAX_TENANT_ID_LENGTH = 200
MAX_PERIOD_KEY_LENGTH = 64


class UsageAlertError(ValueError):
    """Safe validation error for usage alert evaluation/state."""


class UsageAlertStateError(UsageAlertError):
    """Tenant-local alert state is invalid or belongs to another tenant."""


def _validate_tenant_id(value: Any) -> str:
    if (not isinstance(value, str) or not value
            or len(value) > MAX_TENANT_ID_LENGTH or value != value.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in value)):
        raise UsageAlertError("tenant_id is invalid")
    return value


def _validate_period_key(value: Any) -> str | None:
    if value is None:
        return None
    if (not isinstance(value, str) or not value
            or len(value) > MAX_PERIOD_KEY_LENGTH or value != value.strip()
            or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                   for char in value)):
        raise UsageAlertError("period_key is invalid")
    return value


def _validate_percent(value: Any, label: str, default: int) -> int:
    if value is None:
        return default
    if type(value) is not int or not 1 <= value <= 100:
        raise UsageAlertError(label + " must be an integer from 1 to 100")
    return value


def _validate_thresholds(warning_percent: Any, critical_percent: Any) -> tuple[int, int]:
    warning = _validate_percent(warning_percent, "warning_percent", DEFAULT_WARNING_PERCENT)
    critical = _validate_percent(critical_percent, "critical_percent", DEFAULT_CRITICAL_PERCENT)
    if critical < warning:
        raise UsageAlertError("critical_percent must be greater than or equal to warning_percent")
    return warning, critical


def _validate_number(value: Any, label: str, *, allow_negative: bool = False) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise UsageAlertError(label + " must be a finite number")
    if not math.isfinite(float(value)):
        raise UsageAlertError(label + " must be a finite number")
    if not allow_negative and value < 0:
        raise UsageAlertError(label + " must be a non-negative number")
    return value


def _normalise_counters(usage: Any) -> dict[str, int]:
    if not isinstance(usage, Mapping):
        raise UsageAlertError("usage must be an object")
    if "counters" in usage:
        raw = usage.get("counters")
        if not isinstance(raw, Mapping):
            raise UsageAlertError("usage counters must be an object")
    else:
        raw = usage
    for key in raw:
        if key not in USAGE_METRICS:
            raise UsageAlertError("usage contains an unknown metric")
    counters = {}
    for metric in USAGE_METRICS:
        value = raw.get(metric, 0)
        if type(value) is not int or value < 0:
            raise UsageAlertError("usage counters must be non-negative integers")
        counters[metric] = value
    return counters


def _normalise_limits(limits: Any) -> dict[str, int | None]:
    if limits is None:
        limits = DEFAULT_LIMITS
    if not isinstance(limits, Mapping):
        raise UsageAlertError("limits must be an object")
    for key in limits:
        if key not in USAGE_METRICS:
            raise UsageAlertError("limits contains an unknown usage metric")
    normalised = {}
    for metric in USAGE_METRICS:
        value = limits.get(metric)
        if value is None:
            normalised[metric] = None
        elif type(value) is not int or value < 0:
            raise UsageAlertError("quota limit must be a non-negative integer or null")
        else:
            normalised[metric] = value
    return normalised


def _metric_state(used: int, limit: int | None, warning: int, critical: int) -> str:
    if limit is None:
        return STATUS_OK
    if used * 100 >= limit * critical:
        return STATUS_CRITICAL
    if used * 100 >= limit * warning:
        return STATUS_WARNING
    return STATUS_OK


def _alert_record(tenant_id: str, period_key: str | None, metric: str, level: str,
                  used: int, limit: int, remaining: int) -> dict[str, Any]:
    return {
        "kind": ALERT_KIND,
        "tenant_id": tenant_id,
        "period_key": period_key,
        "metric": metric,
        "level": level,
        "used": used,
        "limit": limit,
        "remaining": remaining,
    }


def evaluate_usage_thresholds(tenant_id: Any, usage: Any, limits: Any = None, *,
                              warning_percent: Any = DEFAULT_WARNING_PERCENT,
                              critical_percent: Any = DEFAULT_CRITICAL_PERCENT,
                              period_key: Any = None) -> dict[str, Any]:
    """Pure warning/critical threshold evaluation over A307-style counters/limits."""
    tenant = _validate_tenant_id(tenant_id)
    warning, critical = _validate_thresholds(warning_percent, critical_percent)
    period = _validate_period_key(period_key)
    counters = _normalise_counters(usage)
    limit_map = _normalise_limits(limits)
    metrics = {}
    alerts = []
    warning_metrics = []
    critical_metrics = []
    for metric in USAGE_METRICS:
        used = counters[metric]
        limit = limit_map[metric]
        state = _metric_state(used, limit, warning, critical)
        remaining = None if limit is None else max(limit - used, 0)
        metrics[metric] = {
            "used": used,
            "limit": limit,
            "remaining": remaining,
            "state": state,
        }
        if state == STATUS_CRITICAL:
            critical_metrics.append(metric)
        elif state == STATUS_WARNING:
            warning_metrics.append(metric)
        if state in (STATUS_WARNING, STATUS_CRITICAL):
            alerts.append(_alert_record(tenant, period, metric, state, used, limit, remaining))
    worst = (STATUS_CRITICAL if critical_metrics
             else STATUS_WARNING if warning_metrics else STATUS_OK)
    return {
        "tenant_id": tenant,
        "period_key": period,
        "warning_percent": warning,
        "critical_percent": critical,
        "counters": counters,
        "metrics": metrics,
        "worst_state": worst,
        "warning_metrics": warning_metrics,
        "critical_metrics": critical_metrics,
        "alerts": alerts,
    }


def _default_metric_state() -> dict[str, Any]:
    return {"level": STATUS_OK, "last_emitted_at": {"warning": None, "critical": None}}


def _default_tenant_state(tenant_id: str, period_key: str | None) -> dict[str, Any]:
    return {
        "tenant_id": tenant_id,
        "period_key": period_key,
        "metrics": {metric: _default_metric_state() for metric in USAGE_METRICS},
    }


def _normalise_state(state: Any, tenant_id: str) -> dict[str, Any]:
    if state is None:
        return _default_tenant_state(tenant_id, None)
    if not isinstance(state, Mapping):
        raise UsageAlertStateError("alert state is invalid")
    if state.get("tenant_id") != tenant_id:
        raise UsageAlertStateError("alert state tenant does not match")
    extra = set(state) - {"tenant_id", "period_key", "metrics"}
    if extra:
        raise UsageAlertStateError("alert state is invalid")
    period = state.get("period_key")
    if period is not None:
        if (not isinstance(period, str) or not period
                or len(period) > MAX_PERIOD_KEY_LENGTH or period != period.strip()
                or any(ord(char) < 32 or ord(char) == 127 or char.isspace()
                       for char in period)):
            raise UsageAlertStateError("alert state period is invalid")
    raw_metrics = state.get("metrics", {})
    if not isinstance(raw_metrics, Mapping):
        raise UsageAlertStateError("alert state metrics are invalid")
    for key in raw_metrics:
        if key not in USAGE_METRICS:
            raise UsageAlertStateError("alert state contains an unknown metric")
    metrics = {}
    for metric in USAGE_METRICS:
        raw = raw_metrics.get(metric)
        if raw is None:
            metrics[metric] = _default_metric_state()
            continue
        if not isinstance(raw, Mapping):
            raise UsageAlertStateError("alert state metric is invalid")
        if set(raw) - {"level", "last_emitted_at"}:
            raise UsageAlertStateError("alert state metric is invalid")
        level = raw.get("level", STATUS_OK)
        if level not in THRESHOLD_STATES:
            raise UsageAlertStateError("alert state level is invalid")
        last_raw = raw.get("last_emitted_at", {})
        if not isinstance(last_raw, Mapping):
            raise UsageAlertStateError("alert state emission history is invalid")
        if set(last_raw) - set(ALERT_LEVELS):
            raise UsageAlertStateError("alert state emission history is invalid")
        last = {}
        for alert_level in ALERT_LEVELS:
            value = last_raw.get(alert_level)
            if value is not None:
                if (isinstance(value, bool) or not isinstance(value, (int, float))
                        or not math.isfinite(float(value))):
                    raise UsageAlertStateError("alert state emission history is invalid")
            last[alert_level] = value
        metrics[metric] = {"level": level, "last_emitted_at": last}
    return {"tenant_id": tenant_id, "period_key": period, "metrics": metrics}


def plan_alert_transitions(tenant_id: Any, usage: Any, limits: Any = None, *,
                           state: Any = None, now: Any,
                           cooldown_seconds: Any = 0,
                           warning_percent: Any = DEFAULT_WARNING_PERCENT,
                           critical_percent: Any = DEFAULT_CRITICAL_PERCENT,
                           period_key: Any = None) -> dict[str, Any]:
    """Pure single-tenant alert plan: dedupe/cooldown/escalation state transition.

    Returns deterministic emitted ``alerts`` (eligible alert records only — no
    sending/delivery occurs), ``suppressed`` records with reasons
    ``duplicate_active_state`` or ``cooldown``, and next tenant-local ``state``.
    """
    evaluation = evaluate_usage_thresholds(
        tenant_id, usage, limits, warning_percent=warning_percent,
        critical_percent=critical_percent, period_key=period_key)
    tenant = evaluation["tenant_id"]
    period = evaluation["period_key"]
    now_value = _validate_number(now, "now")
    cooldown = _validate_number(cooldown_seconds, "cooldown_seconds")
    previous = _normalise_state(state, tenant)
    period_changed = previous["period_key"] != period
    next_metrics = {}
    alerts = []
    suppressed = []
    for metric in USAGE_METRICS:
        info = evaluation["metrics"][metric]
        target = info["state"]
        prior_metric = previous["metrics"][metric]
        prior_active = STATUS_OK if period_changed else prior_metric["level"]
        last_emitted = dict(prior_metric["last_emitted_at"])
        next_level = target
        if target == STATUS_OK:
            next_level = STATUS_OK
        elif target == prior_active:
            record = _alert_record(tenant, period, metric, target, info["used"],
                                   info["limit"], info["remaining"])
            record["reason"] = "duplicate_active_state"
            suppressed.append(record)
        else:
            last_at = last_emitted.get(target)
            in_cooldown = (cooldown > 0 and last_at is not None
                           and float(now_value - last_at) < float(cooldown))
            if in_cooldown:
                record = _alert_record(tenant, period, metric, target, info["used"],
                                       info["limit"], info["remaining"])
                record["reason"] = "cooldown"
                record["last_emitted_at"] = last_at
                suppressed.append(record)
            else:
                last_emitted[target] = now_value
                alerts.append(_alert_record(
                    tenant, period, metric, target, info["used"],
                    info["limit"], info["remaining"]))
        next_metrics[metric] = {
            "level": next_level,
            "last_emitted_at": {
                "warning": last_emitted.get("warning"),
                "critical": last_emitted.get("critical"),
            },
        }
    next_state = {"tenant_id": tenant, "period_key": period, "metrics": next_metrics}
    return {
        "tenant_id": tenant,
        "period_key": period,
        "now": now_value,
        "cooldown_seconds": cooldown,
        "evaluation": evaluation,
        "alerts": alerts,
        "suppressed": suppressed,
        "state": next_state,
    }


class UsageAlertTracker:
    """In-memory tenant-isolated alert state holder around the pure planner."""

    def __init__(self):
        self._states: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()

    def evaluate(self, tenant_id: Any, usage: Any, limits: Any = None, *,
                 now: Any, cooldown_seconds: Any = 0,
                 warning_percent: Any = DEFAULT_WARNING_PERCENT,
                 critical_percent: Any = DEFAULT_CRITICAL_PERCENT,
                 period_key: Any = None) -> dict[str, Any]:
        tenant = _validate_tenant_id(tenant_id)
        with self._lock:
            previous = self._states.get(tenant)
            result = plan_alert_transitions(
                tenant, usage, limits, state=previous, now=now,
                cooldown_seconds=cooldown_seconds,
                warning_percent=warning_percent, critical_percent=critical_percent,
                period_key=period_key)
            self._states[tenant] = copy.deepcopy(result["state"])
            return copy.deepcopy(result)

    def state_for(self, tenant_id: Any) -> dict[str, Any] | None:
        tenant = _validate_tenant_id(tenant_id)
        with self._lock:
            state = self._states.get(tenant)
            return copy.deepcopy(state) if state is not None else None

    def reset(self, tenant_id: Any) -> bool:
        tenant = _validate_tenant_id(tenant_id)
        with self._lock:
            existed = tenant in self._states
            self._states.pop(tenant, None)
            return existed


__all__ = [
    "ALERT_KIND",
    "ALERT_LEVELS",
    "DEFAULT_CRITICAL_PERCENT",
    "DEFAULT_LIMITS",
    "DEFAULT_WARNING_PERCENT",
    "STATUS_CRITICAL",
    "STATUS_OK",
    "STATUS_WARNING",
    "THRESHOLD_STATES",
    "USAGE_METRICS",
    "UsageAlertError",
    "UsageAlertStateError",
    "UsageAlertTracker",
    "evaluate_usage_thresholds",
    "plan_alert_transitions",
]

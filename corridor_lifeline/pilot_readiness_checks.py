"""Composable pilot health/readiness dependency checks (A308, stdlib only).

Audit of existing code before adding this module (2026-12-21):
- ``corridor_lifeline/mining_server.py`` ``MiningService.readiness_status``
  (lines 468-493) performs a read-only SQLite required-table check for the
  auth/pilot stores (and the legacy ledger in demo mode) and returns
  ``ready``/``not_ready`` at ``/api/ready``. It has no disk-space threshold,
  configuration-presence check, ``degraded`` state, per-check timeout or
  exception isolation.
- ``corridor_lifeline/cloud_server.py`` ``load_config`` (lines 27-54) validates
  specific environment values fail-closed but returns config values; it is not
  a value-free presence probe and has no composable checks or disk check.
- ``scripts/ops_check.py`` ``build_report`` (line 119) is a read-only local
  diagnostics report; it has no timeout isolation or ready/degraded/not_ready
  aggregation and is not imported by the server.
- Existing tests ``tests/test_pilot_ops_readiness_negative.py``,
  ``tests/test_a14_server_operability.py``, ``tests/test_mining_readiness.py``
  and ``tests/test_backend_contract.py`` cover ``/api/ready``; no composable
  readiness-check module existed before A308.

A308 adds reusable side-effect-free check factories and a timeout/exception
isolated runner. It is NOT wired into ``mining_server.py``; exact wiring points
are listed in the A308 DONE entry. Config checks return variable names and
presence booleans only — never values. Store checks open SQLite read-only and
never create/migrate files. Disk checks use an injectable usage probe so tests
are deterministic. Synthetic/local only; no network/provider/deployment/secrets;
**NOT YET READY FOR PILOTS**.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math
import os
from pathlib import Path
import shutil
import sqlite3
import threading
from typing import Any, Callable

STATUS_OK = "ok"
STATUS_DEGRADED = "degraded"
STATUS_FAILED = "failed"
STATUS_TIMEOUT = "timeout"

VERDICT_READY = "ready"
VERDICT_DEGRADED = "degraded"
VERDICT_NOT_READY = "not_ready"

CHECK_STATUSES = frozenset({STATUS_OK, STATUS_DEGRADED, STATUS_FAILED, STATUS_TIMEOUT})
PROBE_STATUSES = frozenset({STATUS_OK, STATUS_DEGRADED, STATUS_FAILED})

DEFAULT_REQUIRED_TABLES = {
    "auth.sqlite3": ("tenants", "users", "sessions", "auth_audit"),
    "pilot.sqlite3": ("pilot_readings", "pilot_audit"),
}
DEFAULT_TIMEOUT_SECONDS = 1.0
# Bounded SQLite busy wait for transient rollback-journal writer commits.
DEFAULT_STORE_BUSY_TIMEOUT_SECONDS = 1.0

_MAX_NAME_LENGTH = 128
_MAX_CODE_LENGTH = 128
_MAX_DETAIL_LENGTH = 1000


def _validate_name(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(label + " must be a non-empty string")
    text = value.strip()
    if not text or len(text) > _MAX_NAME_LENGTH:
        raise ValueError(label + " must be a non-empty string up to 128 characters")
    if any(ord(char) < 32 or ord(char) == 127 for char in text):
        raise ValueError(label + " must not contain control characters")
    return text


def _validate_timeout(value: Any, label: str = "timeout_seconds") -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(label + " must be a finite positive number")
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(label + " must be a finite positive number")
    return number


def _validate_flag(value: Any, label: str = "required") -> bool:
    if type(value) is not bool:
        raise ValueError(label + " must be a boolean")
    return value


def _validate_probe_result(value: Any) -> dict[str, str] | None:
    if not isinstance(value, Mapping):
        return None
    status = value.get("status")
    code = value.get("code", "")
    detail = value.get("detail", "")
    if status not in PROBE_STATUSES:
        return None
    if (not isinstance(code, str) or not code
            or len(code) > _MAX_CODE_LENGTH
            or any(ord(char) < 32 or ord(char) == 127 for char in code)):
        return None
    if (not isinstance(detail, str) or len(detail) > _MAX_DETAIL_LENGTH
            or any((ord(char) < 32 and char not in "\n\t") or ord(char) == 127
                   for char in detail)):
        return None
    return {"status": status, "code": code, "detail": detail}


@dataclass(frozen=True)
class DependencyCheck:
    """One named readiness probe and its isolation/severity policy."""

    name: str
    probe: Callable[[], Any]
    required: bool = True
    timeout_seconds: float | None = None

    def __post_init__(self):
        object.__setattr__(self, "name", _validate_name(self.name, "check name"))
        if not callable(self.probe):
            raise ValueError("probe must be callable")
        object.__setattr__(self, "required", _validate_flag(self.required))
        if self.timeout_seconds is not None:
            object.__setattr__(
                self, "timeout_seconds",
                _validate_timeout(self.timeout_seconds, "check timeout_seconds"))


def _result(name: str, required: bool, status: str, code: str, detail: str) -> dict[str, Any]:
    return {
        "name": name,
        "required": required,
        "status": status,
        "code": code,
        "detail": detail,
    }


def _coerce_check(item: Any) -> DependencyCheck:
    if isinstance(item, DependencyCheck):
        return item
    if not isinstance(item, Mapping):
        raise ValueError("each check must be a DependencyCheck or mapping")
    allowed = {"name", "probe", "required", "timeout_seconds"}
    unknown = set(item) - allowed
    if unknown:
        raise ValueError("check mapping contains unknown keys: " + ", ".join(sorted(unknown)))
    return DependencyCheck(
        name=item.get("name"),
        probe=item.get("probe"),
        required=item.get("required", True),
        timeout_seconds=item.get("timeout_seconds"),
    )


def _execute_probe(check: DependencyCheck, timeout_seconds: float) -> dict[str, Any]:
    holder: dict[str, Any] = {}

    def run_probe():
        try:
            holder["value"] = check.probe()
        except BaseException as exc:  # Isolate failures; never include message text.
            holder["error"] = exc

    worker = threading.Thread(
        target=run_probe,
        name="pilot-readiness-check-" + check.name[:48],
        daemon=True,
    )
    worker.start()
    worker.join(timeout_seconds)
    if worker.is_alive():
        return _result(check.name, check.required, STATUS_TIMEOUT, "timeout",
                       "check exceeded timeout of %gs" % timeout_seconds)
    if "error" in holder:
        return _result(check.name, check.required, STATUS_FAILED, "exception",
                       "check raised " + type(holder["error"]).__name__)
    if "value" not in holder:
        return _result(check.name, check.required, STATUS_FAILED, "invalid_result",
                       "probe returned an invalid check result")
    normalized = _validate_probe_result(holder["value"])
    if normalized is None:
        return _result(check.name, check.required, STATUS_FAILED, "invalid_result",
                       "probe returned an invalid check result")
    return _result(check.name, check.required, normalized["status"],
                   normalized["code"], normalized["detail"])


def aggregate_verdict(results: Any) -> str:
    """Aggregate check results into ready / degraded / not_ready.

    A failed or timed-out required check is ``not_ready``. Otherwise any
    degraded check, or any failed/timed-out optional check, is ``degraded``.
    All-ok results (including an empty list) are ``ready``.
    """
    if isinstance(results, (str, bytes)) or not hasattr(results, "__iter__"):
        raise ValueError("results must be an iterable of check result mappings")
    validated = []
    for item in results:
        if not isinstance(item, Mapping):
            raise ValueError("each check result must be a mapping")
        status = item.get("status")
        if status not in CHECK_STATUSES:
            raise ValueError("check result status is invalid")
        required = item.get("required", True)
        if type(required) is not bool:
            raise ValueError("check result required must be a boolean")
        validated.append((required, status))
    if any(required and status in (STATUS_FAILED, STATUS_TIMEOUT)
           for required, status in validated):
        return VERDICT_NOT_READY
    if any(status in (STATUS_DEGRADED, STATUS_FAILED, STATUS_TIMEOUT)
           for required, status in validated):
        return VERDICT_DEGRADED
    return VERDICT_READY


def run_readiness_checks(checks: Any, *, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS) -> dict[str, Any]:
    """Run composable checks with per-check timeout and exception isolation.

    Returns deterministic JSON-safe data: ``verdict``, ordered ``checks`` and a
    status-count ``summary``. No timestamps, durations, paths or secret values
    are added here; official check details are safe structural metadata only.
    """
    default_timeout = _validate_timeout(timeout_seconds)
    if isinstance(checks, (str, bytes)) or not hasattr(checks, "__iter__"):
        raise ValueError("checks must be an iterable of DependencyCheck or mappings")
    normalized = [_coerce_check(item) for item in checks]
    names = [check.name for check in normalized]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise ValueError("duplicate check name(s): " + ", ".join(duplicates))
    results = []
    for check in normalized:
        effective_timeout = check.timeout_seconds if check.timeout_seconds is not None else default_timeout
        results.append(_execute_probe(check, effective_timeout))
    summary = {STATUS_OK: 0, STATUS_DEGRADED: 0, STATUS_FAILED: 0, STATUS_TIMEOUT: 0}
    for item in results:
        summary[item["status"]] += 1
    return {
        "verdict": aggregate_verdict(results),
        "checks": results,
        "summary": {
            "total": len(results),
            STATUS_OK: summary[STATUS_OK],
            STATUS_DEGRADED: summary[STATUS_DEGRADED],
            STATUS_FAILED: summary[STATUS_FAILED],
            STATUS_TIMEOUT: summary[STATUS_TIMEOUT],
        },
    }


def _clean_key_names(values: Any, label: str) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)) or not hasattr(values, "__iter__"):
        raise ValueError(label + " must be an iterable of environment variable names")
    cleaned = [_validate_name(item, label + " entry") for item in values]
    if len(set(cleaned)) != len(cleaned):
        raise ValueError(label + " must not contain duplicate names")
    return tuple(cleaned)


def config_presence_check(environ: Mapping[str, Any] | None = None, *,
                          required_keys: Any = (), optional_keys: Any = (),
                          name: str = "config", required: bool = True,
                          timeout_seconds: float | None = None) -> DependencyCheck:
    """Check configured env variable names are present without exposing values.

    A name is present only when its mapping value is a non-blank string. Details
    and codes list missing variable names only; values are never returned,
    formatted or included in reports, including secret/token values.
    """
    env = os.environ if environ is None else environ
    if not isinstance(env, Mapping):
        raise ValueError("environ must be a mapping")
    required_names = _clean_key_names(required_keys, "required_keys")
    optional_names = _clean_key_names(optional_keys, "optional_keys")
    overlap = sorted(set(required_names) & set(optional_names))
    if overlap:
        raise ValueError("required_keys and optional_keys overlap: " + ", ".join(overlap))
    severity = _validate_flag(required)

    def probe():
        def missing(names):
            return [key for key in names
                    if key not in env
                    or not isinstance(env[key], str)
                    or env[key].strip() == ""]
        missing_required = missing(required_names)
        missing_optional = missing(optional_names)
        if missing_required:
            return {
                "status": STATUS_FAILED,
                "code": "config_missing_required",
                "detail": "missing required config names: " + ", ".join(sorted(missing_required)),
            }
        if missing_optional:
            return {
                "status": STATUS_DEGRADED,
                "code": "config_missing_optional",
                "detail": "missing optional config names: " + ", ".join(sorted(missing_optional)),
            }
        return {
            "status": STATUS_OK,
            "code": "config_ok",
            "detail": "all %d required and %d optional config name(s) present"
                      % (len(required_names), len(optional_names)),
        }

    return DependencyCheck(name=name, probe=probe, required=severity,
                           timeout_seconds=timeout_seconds)


def store_check(data_dir: Any, *, required_databases: Any = None,
                required_tables: Mapping[str, Any] | None = None,
                name: str = "store", required: bool = True,
                timeout_seconds: float | None = None) -> DependencyCheck:
    """Read-only SQLite presence/integrity/required-table check for the pilot stores."""
    directory = Path(data_dir)
    if required_databases is None:
        databases = tuple(DEFAULT_REQUIRED_TABLES.keys())
    else:
        if isinstance(required_databases, (str, bytes)) or not hasattr(required_databases, "__iter__"):
            raise ValueError("required_databases must be an iterable of database filenames")
        databases = tuple(_validate_name(item, "database name") for item in required_databases)
        if len(set(databases)) != len(databases):
            raise ValueError("required_databases must not contain duplicate names")
    if not databases:
        raise ValueError("required_databases must not be empty")
    for db in databases:
        if "/" in db or "\\" in db or db in (".", ".."):
            raise ValueError("database name must be a plain filename")
    if required_tables is None:
        table_map = {db: tuple(DEFAULT_REQUIRED_TABLES.get(db, ())) for db in databases}
    else:
        if not isinstance(required_tables, Mapping):
            raise ValueError("required_tables must be a mapping of database name to table names")
        unknown = set(required_tables) - set(databases)
        if unknown:
            raise ValueError("required_tables contains databases not in required_databases: "
                             + ", ".join(sorted(str(item) for item in unknown)))
        table_map = {}
        for db in databases:
            names = required_tables.get(db, ())
            if isinstance(names, (str, bytes)) or not hasattr(names, "__iter__"):
                raise ValueError("table names for %s must be an iterable" % db)
            cleaned = tuple(_validate_name(table, "table name") for table in names)
            if len(set(cleaned)) != len(cleaned):
                raise ValueError("duplicate table names for %s" % db)
            table_map[db] = cleaned
    severity = _validate_flag(required)

    def probe():
        failures = []
        for db in databases:
            path = directory / db
            if path.is_symlink() or (path.exists() and not path.is_file()):
                failures.append(db + ": not_regular_file")
                continue
            if not path.exists():
                failures.append(db + ": missing")
                continue
            connection = None
            try:
                connection = sqlite3.connect(
                    path.resolve(strict=True).as_uri() + "?mode=ro", uri=True,
                    timeout=DEFAULT_STORE_BUSY_TIMEOUT_SECONDS)
                rows = [row[0] for row in connection.execute("PRAGMA integrity_check").fetchall()]
                if rows != ["ok"]:
                    failures.append(db + ": integrity_failed")
                    continue
                tables = {row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                missing = [table for table in table_map[db] if table not in tables]
                if missing:
                    failures.append(db + ": missing_tables=" + ",".join(sorted(missing)))
            except (sqlite3.Error, OSError, ValueError):
                failures.append(db + ": unreadable")
            finally:
                if connection is not None:
                    try:
                        connection.close()
                    except sqlite3.Error:
                        pass
        if failures:
            return {
                "status": STATUS_FAILED,
                "code": "store_not_ready",
                "detail": "; ".join(failures),
            }
        return {
            "status": STATUS_OK,
            "code": "store_ok",
            "detail": "%d database(s) integrity ok and required tables present" % len(databases),
        }

    return DependencyCheck(name=name, probe=probe, required=severity,
                           timeout_seconds=timeout_seconds)


def disk_space_check(path: Any, minimum_free_bytes: int, *,
                     name: str = "disk_space", required: bool = True,
                     timeout_seconds: float | None = None,
                     usage_fn: Callable[[Any], Any] | None = None) -> DependencyCheck:
    """Check free disk space at path against a threshold using an injectable probe."""
    if type(minimum_free_bytes) is not int or minimum_free_bytes < 0:
        raise ValueError("minimum_free_bytes must be a non-negative integer")
    target = Path(path)
    if usage_fn is not None and not callable(usage_fn):
        raise ValueError("usage_fn must be callable")
    severity = _validate_flag(required)
    usage_probe = shutil.disk_usage if usage_fn is None else usage_fn

    def probe():
        try:
            usage = usage_probe(target)
            free = usage.free
        except (OSError, ValueError, TypeError, AttributeError):
            return {
                "status": STATUS_FAILED,
                "code": "disk_space_unavailable",
                "detail": "disk usage unavailable",
            }
        if type(free) is not int or free < 0:
            return {
                "status": STATUS_FAILED,
                "code": "disk_space_invalid",
                "detail": "disk usage returned invalid free bytes",
            }
        detail = "free_bytes=%d minimum_free_bytes=%d" % (free, minimum_free_bytes)
        if free < minimum_free_bytes:
            return {"status": STATUS_FAILED, "code": "disk_space_low", "detail": detail}
        return {"status": STATUS_OK, "code": "disk_space_ok", "detail": detail}

    return DependencyCheck(name=name, probe=probe, required=severity,
                           timeout_seconds=timeout_seconds)


__all__ = [
    "CHECK_STATUSES",
    "DEFAULT_REQUIRED_TABLES",
    "DEFAULT_STORE_BUSY_TIMEOUT_SECONDS",
    "DEFAULT_TIMEOUT_SECONDS",
    "DependencyCheck",
    "PROBE_STATUSES",
    "STATUS_DEGRADED",
    "STATUS_FAILED",
    "STATUS_OK",
    "STATUS_TIMEOUT",
    "VERDICT_DEGRADED",
    "VERDICT_NOT_READY",
    "VERDICT_READY",
    "aggregate_verdict",
    "config_presence_check",
    "disk_space_check",
    "run_readiness_checks",
    "store_check",
]

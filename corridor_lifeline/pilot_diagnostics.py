"""Redacted, tenant-scoped pilot support diagnostics snapshot backend (A315).

Audit of existing code before adding this module (2026-12-21):
- ``scripts/ops_check.py`` ``build_report`` (line 119) is a read-only local
  diagnostics report, but it includes ``data_dir`` paths, database metadata
  and recent pilot-audit rows (tenant/entity details) and has no tenant-scoped
  redaction/size-cap/version snapshot contract. It is not imported by the
  server.
- ``corridor_lifeline/pilot_readiness_checks.py`` (A308) provides composable
  store/config/disk checks with timeout and exception isolation; this module
  reuses its runner for a safe readiness summary instead of duplicating it.
- ``corridor_lifeline/tenant_export_bundle.py`` (A297) builds an in-memory
  export bundle with tenant checks/redaction but is an export library, not a
  redacted support-diagnostics snapshot; no diagnostics module existed before
  A315.

A315 adds a NEW stdlib-only module with:
1. ``redact_diagnostics``/``redact_text`` guards for sensitive keys, emails,
   bearer/assignment tokens, credentialed URLs, query secrets and known token
   prefixes, plus bounded depth/items/string length and non-string/bytes/object
   redaction (never calls ``repr``/``str`` on arbitrary objects).
2. ``build_diagnostics_snapshot`` which requires an authenticated tenant
   principal validated by the supplied auth object (tenant derived only from
   the validated principal), collects safe versions (Python/SQLite/diagnostics
   format/schema user_version), tenant-scoped counts only (never row text,
   emails, site IDs, filenames or audit details), a compact readiness summary
   from A308 readiness checks/report, and redacted optional metadata. The
   snapshot has a deterministic JSON byte-size cap (``DiagnosticsSizeExceeded``
   on oversize; no silent truncation of required fields).

Not wired into ``mining_server.py`` or any existing file by A315; exact wiring
points are listed in the A308/A315 DONE evidence. Synthetic/local only; no
network/provider calls, no real data/secrets, frontend/UI untouched;
**NOT YET READY FOR PILOTS** retained.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import platform
import re
import sqlite3
from typing import Any

from . import pilot_readiness_checks

DIAGNOSTICS_FORMAT = "atlasiq-pilot-diagnostics"
DIAGNOSTICS_VERSION = 1
DEFAULT_MAX_BYTES = 64 * 1024
DEFAULT_MAX_STRING_LENGTH = 256
DEFAULT_MAX_ITEMS = 100
DEFAULT_MAX_DEPTH = 6
REDACTED = "[REDACTED]"
REDACTED_EMAIL = "[REDACTED_EMAIL]"
REDACTED_KEY = "[REDACTED_KEY]"
TRUNCATED_SUFFIX = "[TRUNCATED]"
TRUNCATED_DEPTH = "[TRUNCATED_DEPTH]"
TRUNCATED_ITEMS = "[TRUNCATED_ITEMS]"
SENSITIVE_KEY = "[REDACTED]"

READINESS_VERDICTS = frozenset({
    pilot_readiness_checks.VERDICT_READY,
    pilot_readiness_checks.VERDICT_DEGRADED,
    pilot_readiness_checks.VERDICT_NOT_READY,
})
FEEDBACK_STATUSES = ("new", "triaged", "actioned", "closed")
_GENERATED_AT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_SENSITIVE_KEY = re.compile(
    r"(?i)(?:password|passwd|passphrase|secret|token|api[_-]?key|apikey|"
    r"authorization|cookie|csrf|session|credential|private[_-]?key|access[_-]?key|"
    r"dsn|e[-_]?mail|phone|mobile|address|contact|site[_-]?id|siteid|actor|"
    r"user[_-]?name|username|full[_-]?name|filename|file[_-]?name|tenant[_-]?id|"
    r"tenantid|path|url|host)"
)
_EMAIL_PATTERN = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_URL_CREDENTIALS = re.compile(r"(?i)\b(https?://)[^/\s:@]+:[^/\s@]+@")
_QUERY_SECRET = re.compile(
    r"(?i)([?&](?:token|key|api[_-]?key|secret|password|passwd|auth|"
    r"session|email)=)[^&\s#]+"
)
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(password|passwd|passphrase|secret|token|api[_-]?key|authorization|"
    r"cookie|csrf|session|credential|access[_-]?key)\b(\s*[:=]\s*)"
    r"(\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)
_BEARER = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}")
_KNOWN_TOKEN = re.compile(
    r"(?i)\b(?:otc_|sk-|gh[pousr]_|AKIA|glpat-|xox[baprs]-)[A-Za-z0-9._~+/=-]{8,}"
)
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")


class DiagnosticsError(RuntimeError):
    """Diagnostics snapshot refused generically (no tenant/PII/secret details)."""


class DiagnosticsSizeExceeded(DiagnosticsError):
    """Serialized diagnostics snapshot exceeded its configured byte cap."""


def _validate_positive_int(value: Any, label: str) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError(label + " must be a positive integer")
    return value


def _truncate_text(text: str, max_length: int) -> str:
    if len(text) <= max_length:
        return text
    if max_length <= len(TRUNCATED_SUFFIX):
        return text[:max_length]
    return text[:max_length - len(TRUNCATED_SUFFIX)] + TRUNCATED_SUFFIX


def redact_text(text: Any, *, max_length: int = DEFAULT_MAX_STRING_LENGTH) -> str:
    """Redact secret/PII patterns in text and cap its length."""
    if not isinstance(text, str):
        return SENSITIVE_KEY
    max_length = _validate_positive_int(max_length, "max_length")
    result = _URL_CREDENTIALS.sub(r"\1" + REDACTED + "@", text)
    result = _QUERY_SECRET.sub(r"\1" + REDACTED, result)
    result = _SECRET_ASSIGNMENT.sub(r"\1\2" + REDACTED, result)
    result = _BEARER.sub(REDACTED, result)
    result = _KNOWN_TOKEN.sub(REDACTED, result)
    result = _JWT.sub(REDACTED, result)
    result = _EMAIL_PATTERN.sub(REDACTED_EMAIL, result)
    return _truncate_text(result, max_length)


def _redact_key(key: Any, max_items: int) -> str:
    if not isinstance(key, str) or not key.strip():
        return REDACTED_KEY
    if (len(key) > 128 or any(ord(char) < 32 or ord(char) == 127 for char in key)
            or _EMAIL_PATTERN.search(key)
            or _KNOWN_TOKEN.search(key) or _JWT.search(key)):
        return REDACTED_KEY
    return key


def _unique_key(base: str, used: set[str]) -> str:
    if base not in used:
        used.add(base)
        return base
    index = 2
    while "%s_%d" % (base, index) in used:
        index += 1
    candidate = "%s_%d" % (base, index)
    used.add(candidate)
    return candidate


def _redact_value(value: Any, *, depth: int, max_depth: int, max_items: int,
                  max_string_length: int) -> Any:
    if depth > max_depth:
        return TRUNCATED_DEPTH
    if value is None or type(value) is bool or type(value) is int:
        return value
    if type(value) is float:
        return value if math.isfinite(value) else "[NON_FINITE]"
    if isinstance(value, str):
        return redact_text(value, max_length=max_string_length)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "[REDACTED_BYTES]"
    if isinstance(value, Mapping):
        if depth >= max_depth:
            return TRUNCATED_DEPTH
        output: dict[str, Any] = {}
        used: set[str] = set()
        items = list(value.items())
        for raw_key, raw_value in items[:max_items]:
            key = _redact_key(raw_key, max_items)
            if (not isinstance(raw_key, str)
                    or _SENSITIVE_KEY.search(raw_key)):
                key = _unique_key(key, used)
                output[key] = SENSITIVE_KEY
                continue
            key = _unique_key(key, used)
            output[key] = _redact_value(
                raw_value, depth=depth + 1, max_depth=max_depth,
                max_items=max_items, max_string_length=max_string_length)
        if len(items) > max_items:
            output["_truncated_items"] = True
        return output
    if isinstance(value, (list, tuple)):
        if depth >= max_depth:
            return TRUNCATED_DEPTH
        items = list(value[:max_items])
        output = [
            _redact_value(item, depth=depth + 1, max_depth=max_depth,
                          max_items=max_items, max_string_length=max_string_length)
            for item in items
        ]
        if len(value) > max_items:
            output.append(TRUNCATED_ITEMS)
        return output
    # Never stringify arbitrary objects: their repr/str could leak secrets.
    return "[UNSUPPORTED_TYPE]"


def redact_diagnostics(value: Any, *, max_string_length: int = DEFAULT_MAX_STRING_LENGTH,
                       max_items: int = DEFAULT_MAX_ITEMS,
                       max_depth: int = DEFAULT_MAX_DEPTH) -> Any:
    """Recursively redact secrets/PII and bound depth/items/string length."""
    max_string_length = _validate_positive_int(max_string_length, "max_string_length")
    max_items = _validate_positive_int(max_items, "max_items")
    if type(max_depth) is not int or max_depth < 0:
        raise ValueError("max_depth must be a non-negative integer")
    return _redact_value(
        value, depth=0, max_depth=max_depth, max_items=max_items,
        max_string_length=max_string_length)


def _normalise_generated_at(value: Any) -> str:
    if value is None:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not isinstance(value, str) or not _GENERATED_AT.fullmatch(value):
        raise ValueError("generated_at must be a UTC ISO-8601 timestamp ending in Z")
    return value


def _validated_tenant_id(principal: Any, auth: Any) -> str:
    if not isinstance(principal, Mapping):
        raise DiagnosticsError("diagnostics request is not authorized")
    request_check = getattr(auth, "require_tenant", None)
    if not callable(request_check):
        raise DiagnosticsError("diagnostics request is not authorized")
    try:
        validated = request_check(principal, principal.get("tenant_id"))
    except Exception:
        raise DiagnosticsError("diagnostics request is not authorized") from None
    tenant_id = validated.get("tenant_id") if isinstance(validated, Mapping) else None
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise DiagnosticsError("diagnostics request is not authorized")
    return tenant_id


def _open_readonly(path: Path) -> sqlite3.Connection | None:
    try:
        if path.is_symlink() or not path.is_file():
            return None
        connection = sqlite3.connect(
            path.resolve(strict=True).as_uri() + "?mode=ro", uri=True, timeout=0.1)
        rows = [row[0] for row in connection.execute("PRAGMA integrity_check").fetchall()]
        if rows != ["ok"]:
            connection.close()
            return None
        return connection
    except (OSError, ValueError, sqlite3.Error):
        return None


def _table_exists(connection: sqlite3.Connection, table: str) -> bool:
    try:
        row = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table,)).fetchone()
        return row is not None
    except sqlite3.Error:
        return False


def _scalar(connection: sqlite3.Connection, sql: str, params: tuple[Any, ...]) -> int | None:
    try:
        value = connection.execute(sql, params).fetchone()[0]
        return int(value) if type(value) is int and value >= 0 else None
    except (sqlite3.Error, TypeError, ValueError):
        return None


def _user_version(connection: sqlite3.Connection | None) -> int | None:
    if connection is None:
        return None
    try:
        value = connection.execute("PRAGMA user_version").fetchone()[0]
        return int(value) if type(value) is int and value >= 0 else None
    except (sqlite3.Error, TypeError, ValueError):
        return None


def _collect_store_state(directory: Path, tenant_id: str) -> tuple[dict[str, Any], dict[str, int | None]]:
    counts: dict[str, Any] = {
        "store_availability": {"auth": False, "pilot": False},
        "users": None,
        "readings": None,
        "sites": None,
        "pilot_audit": None,
        "feedback_total": None,
        "feedback_by_status": None,
        "document_uploads": None,
        "tenant_audit": None,
    }
    schema_versions = {"auth.sqlite3": None, "pilot.sqlite3": None}
    auth_db = _open_readonly(directory / "auth.sqlite3")
    pilot_db = _open_readonly(directory / "pilot.sqlite3")
    try:
        if auth_db is not None:
            counts["store_availability"]["auth"] = True
            schema_versions["auth.sqlite3"] = _user_version(auth_db)
            if _table_exists(auth_db, "users"):
                counts["users"] = _scalar(
                    auth_db, "SELECT COUNT(*) FROM users WHERE tenant_id=?", (tenant_id,))
        if pilot_db is not None:
            counts["store_availability"]["pilot"] = True
            schema_versions["pilot.sqlite3"] = _user_version(pilot_db)
            if _table_exists(pilot_db, "pilot_readings"):
                counts["readings"] = _scalar(
                    pilot_db,
                    "SELECT COUNT(*) FROM pilot_readings WHERE tenant_id=?", (tenant_id,))
                counts["sites"] = _scalar(
                    pilot_db,
                    "SELECT COUNT(DISTINCT site_id) FROM pilot_readings WHERE tenant_id=?",
                    (tenant_id,))
            if _table_exists(pilot_db, "pilot_audit"):
                counts["pilot_audit"] = _scalar(
                    pilot_db, "SELECT COUNT(*) FROM pilot_audit WHERE tenant_id=?", (tenant_id,))
            if _table_exists(pilot_db, "pilot_feedback"):
                counts["feedback_total"] = _scalar(
                    pilot_db, "SELECT COUNT(*) FROM pilot_feedback WHERE tenant_id=?",
                    (tenant_id,))
                counts["feedback_by_status"] = {
                    status: _scalar(
                        pilot_db,
                        "SELECT COUNT(*) FROM pilot_feedback WHERE tenant_id=? AND status=?",
                        (tenant_id, status))
                    for status in FEEDBACK_STATUSES
                }
            if _table_exists(pilot_db, "pilot_document_uploads"):
                counts["document_uploads"] = _scalar(
                    pilot_db,
                    "SELECT COUNT(*) FROM pilot_document_uploads WHERE tenant_id=?",
                    (tenant_id,))
            if _table_exists(pilot_db, "tenant_audit_log"):
                counts["tenant_audit"] = _scalar(
                    pilot_db, "SELECT COUNT(*) FROM tenant_audit_log WHERE tenant_id=?",
                    (tenant_id,))
        return counts, schema_versions
    finally:
        for connection in (auth_db, pilot_db):
            if connection is not None:
                try:
                    connection.close()
                except sqlite3.Error:
                    pass


def _summarise_readiness_report(report: Any) -> dict[str, Any]:
    if not isinstance(report, Mapping):
        raise DiagnosticsError("readiness report is invalid")
    verdict = report.get("verdict")
    if verdict not in READINESS_VERDICTS:
        raise DiagnosticsError("readiness report is invalid")
    raw_checks = report.get("checks", [])
    if raw_checks is None:
        raw_checks = []
    if isinstance(raw_checks, (str, bytes)) or not hasattr(raw_checks, "__iter__"):
        raise DiagnosticsError("readiness report is invalid")
    checks: list[dict[str, Any]] = []
    counts = {"total": 0, "ok": 0, "degraded": 0, "failed": 0, "timeout": 0}
    for item in raw_checks:
        if not isinstance(item, Mapping):
            raise DiagnosticsError("readiness report is invalid")
        name = item.get("name")
        status = item.get("status")
        code = item.get("code")
        required = item.get("required", True)
        if (not isinstance(name, str) or not name or status not in pilot_readiness_checks.CHECK_STATUSES
                or type(required) is not bool):
            raise DiagnosticsError("readiness report is invalid")
        if code is not None and not isinstance(code, str):
            raise DiagnosticsError("readiness report is invalid")
        safe = {
            "name": redact_text(name, max_length=64),
            "status": status,
            "required": required,
            "code": redact_text(code if isinstance(code, str) else "", max_length=64),
        }
        checks.append(safe)
        counts["total"] += 1
        counts[status] += 1
    summary = report.get("summary")
    if summary is not None:
        if not isinstance(summary, Mapping):
            raise DiagnosticsError("readiness report is invalid")
        provided = {}
        for key in ("total", "ok", "degraded", "failed", "timeout"):
            if type(summary.get(key)) is not int or summary[key] < 0:
                raise DiagnosticsError("readiness report is invalid")
            provided[key] = summary[key]
        if provided["total"] != sum(provided[key] for key in ("ok", "degraded", "failed", "timeout")):
            raise DiagnosticsError("readiness report is invalid")
        if checks and provided != counts:
            raise DiagnosticsError("readiness report is invalid")
        if not checks:
            counts = provided
    return {"verdict": verdict, "summary": counts, "checks": checks}


def _compose_readiness(data_dir: Any, *, readiness_report: Any, readiness_checks: Any,
                       readiness_timeout_seconds: Any, min_free_bytes: Any,
                       config_env: Any, required_config_keys: Any,
                       optional_config_keys: Any) -> dict[str, Any]:
    if readiness_report is not None:
        return _summarise_readiness_report(readiness_report)
    if readiness_checks is not None:
        report = pilot_readiness_checks.run_readiness_checks(
            readiness_checks, timeout_seconds=readiness_timeout_seconds)
        return _summarise_readiness_report(report)
    if min_free_bytes is not None and (type(min_free_bytes) is not int or min_free_bytes < 0):
        raise ValueError("min_free_bytes must be a non-negative integer or None")
    checks = [pilot_readiness_checks.store_check(data_dir, name="store")]
    if min_free_bytes is not None:
        checks.append(pilot_readiness_checks.disk_space_check(
            data_dir, min_free_bytes, name="disk_space"))
    if required_config_keys or optional_config_keys:
        checks.append(pilot_readiness_checks.config_presence_check(
            config_env, required_keys=required_config_keys,
            optional_keys=optional_config_keys, name="config"))
    report = pilot_readiness_checks.run_readiness_checks(
        checks, timeout_seconds=readiness_timeout_seconds)
    return _summarise_readiness_report(report)


def build_diagnostics_snapshot(principal: Any, *, auth: Any, data_dir: Any,
                               metadata: Any = None,
                               readiness_report: Any = None,
                               readiness_checks: Any = None,
                               readiness_timeout_seconds: float = 1.0,
                               min_free_bytes: Any = None,
                               config_env: Any = None,
                               required_config_keys: Any = (),
                               optional_config_keys: Any = (),
                               generated_at: Any = None,
                               max_bytes: int = DEFAULT_MAX_BYTES,
                               max_string_length: int = DEFAULT_MAX_STRING_LENGTH,
                               max_items: int = DEFAULT_MAX_ITEMS,
                               max_depth: int = DEFAULT_MAX_DEPTH) -> dict[str, Any]:
    """Build a redacted tenant-scoped diagnostics snapshot with a size cap."""
    max_bytes = _validate_positive_int(max_bytes, "max_bytes")
    max_string_length = _validate_positive_int(max_string_length, "max_string_length")
    max_items = _validate_positive_int(max_items, "max_items")
    if type(max_depth) is not int or max_depth < 0:
        raise ValueError("max_depth must be a non-negative integer")
    if min_free_bytes is not None and (type(min_free_bytes) is not int or min_free_bytes < 0):
        raise ValueError("min_free_bytes must be a non-negative integer or None")
    timestamp = _normalise_generated_at(generated_at)
    tenant_id = _validated_tenant_id(principal, auth)
    try:
        directory = Path(data_dir)
    except (TypeError, ValueError) as exc:
        raise DiagnosticsError("diagnostics store unavailable") from exc
    if metadata is None:
        metadata = {}
    if not isinstance(metadata, Mapping):
        raise ValueError("metadata must be a mapping or None")
    safe_metadata = redact_diagnostics(
        metadata, max_string_length=max_string_length,
        max_items=max_items, max_depth=max_depth)
    counts, schema_versions = _collect_store_state(directory, tenant_id)
    readiness = _compose_readiness(
        directory, readiness_report=readiness_report,
        readiness_checks=readiness_checks,
        readiness_timeout_seconds=readiness_timeout_seconds,
        min_free_bytes=min_free_bytes, config_env=config_env,
        required_config_keys=required_config_keys,
        optional_config_keys=optional_config_keys)
    tenant_ref = "sha256:" + hashlib.sha256(tenant_id.encode("utf-8")).hexdigest()[:16]
    snapshot = {
        "service": "AtlasIQ",
        "format": DIAGNOSTICS_FORMAT,
        "version": DIAGNOSTICS_VERSION,
        "generated_at": timestamp,
        "tenant_ref": tenant_ref,
        "versions": {
            "diagnostics_format": DIAGNOSTICS_FORMAT,
            "diagnostics_version": DIAGNOSTICS_VERSION,
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "schema_user_version": schema_versions,
        },
        "counts": counts,
        "readiness": readiness,
        "metadata": safe_metadata,
    }
    encoded = json.dumps(
        snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        allow_nan=False).encode("utf-8")
    if len(encoded) > max_bytes:
        raise DiagnosticsSizeExceeded(
            "diagnostics snapshot exceeds size cap: %d bytes > %d bytes"
            % (len(encoded), max_bytes))
    return snapshot


__all__ = [
    "DEFAULT_MAX_BYTES",
    "DEFAULT_MAX_DEPTH",
    "DEFAULT_MAX_ITEMS",
    "DEFAULT_MAX_STRING_LENGTH",
    "DIAGNOSTICS_FORMAT",
    "DIAGNOSTICS_VERSION",
    "DiagnosticsError",
    "DiagnosticsSizeExceeded",
    "REDACTED",
    "build_diagnostics_snapshot",
    "redact_diagnostics",
    "redact_text",
]

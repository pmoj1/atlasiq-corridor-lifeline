"""Tenant-scoped pilot bulk-import validation backend (A313, stdlib only).

Audit of existing capabilities before adding this module (2026-12-21):
- ``fuel_ingestion.parse_csv`` already validates the fixed fuel/runway CSV
  template (required first six columns, optional delivery columns, canonical
  units, duplicate site_id+instant detection, 500 rows / 1 MB caps and
  ``{'row': n, 'errors': [...]}`` row reports) and ``validate_reading``
  produces normalized runway readings; ``pilot_data.PilotStore.insert_csv``
  additionally skips exact duplicates already stored for one tenant.
- ``pilot_document_ingestion`` extracts CSV/XLSX/DOCX/PDF tables and proposes
  canonical mappings for site/tank/fleet/corridor fields (including
  ``corridor_id``/``corridor_name``/``road_status``, ``site_*`` and fuel
  fields), but it is an upload/extraction/mapping pipeline, not a typed
  bulk-import validator with per-row line-numbered errors, tenant-scoped
  dry-run metadata, existing-record duplicate checks and no-partial-commit
  semantics for corridor/site/fuel imports.
- ``mining_server.pilot_import_csv`` is fuel-only and writes readings after
  parsing; this module adds the reusable validation/dry-run seam without
  touching the server, stores, CLI or frontend.

Contract and no-partial-commit semantics:
- ``kind`` must be one of ``corridor``, ``site`` or ``fuel``. The caller must
  supply ``tenant_id`` from the authenticated session (it is never read from
  CSV headers/rows or existing records); result metadata echoes the validated
  tenant_id. CSV columns are allowlisted canonical fields only: required
  columns must be present, optional columns may be omitted, and duplicate,
  empty or unknown columns/fields (including ``tenant_id``) are rejected with
  static messages that never echo caller values. Fuel rows reuse
  ``fuel_ingestion.validate_reading`` so normalization stays identical to the
  existing pilot readings import.
- CSV input is UTF-8 text/bytes with optional BOM; row errors include the
  physical 1-based ``line`` number (header line 1, file-level errors line 0),
  blank lines are ignored, strict CSV parsing stops if record boundaries are
  untrustworthy, and malformed field counts are per-row errors.
- Duplicate detection flags later duplicate rows inside one import and also
  matches ``existing_records`` for the SAME tenant only (foreign/missing
  tenant rows are ignored, never leaked or counted). Identities are
  ``site_id`` for site imports, ``corridor_id+segment_id+effective_at`` for
  corridor imports, and ``site_id+measured_at`` (UTC-normalized) for fuel
  imports, matching the existing fuel parser's duplicate rule.
- Hard caps are ``MAX_IMPORT_BYTES`` (1,000,000 UTF-8 bytes) and
  ``MAX_IMPORT_ROWS`` (500 data rows); callers may request lower caps but not
  raise them above the hard caps. Oversized input, row-cap overflow, header
  errors, empty imports, malformed/oversized fields and duplicate rows all
  mark the result invalid.
- The module is pure validation/dry-run: it never writes, deletes or mutates
  stores, rows or payloads. Every result has ``dry_run=True``,
  ``commit_performed=False``, ``writes_performed=0``, ``no_partial_commit=True``
  and ``commit_ready``; ``committable_rows`` is populated ONLY when the entire
  import is valid (empty otherwise), so a wiring layer cannot accidentally
  commit a valid subset of a partially invalid file. A future persistence
  lane must still perform its own authenticated tenant transaction/atomic
  all-or-nothing insert, quota enforcement and audit write.
"""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from datetime import datetime, timezone
import csv
import io
import json
import math
import re

from . import fuel_ingestion

SCHEMA_VERSION = 1
KIND_CORRIDOR = "corridor"
KIND_SITE = "site"
KIND_FUEL = "fuel"
SUPPORTED_KINDS = (KIND_CORRIDOR, KIND_SITE, KIND_FUEL)

MAX_IMPORT_BYTES = 1_000_000
MAX_IMPORT_ROWS = 500
MAX_FIELD_CHARS = 4096
MAX_TENANT_ID_LENGTH = 200
MAX_IDENTIFIER_CHARS = 128
MAX_NAME_CHARS = 200
MAX_ADDRESS_CHARS = 300
MAX_REGION_CHARS = 100
MAX_STATUS_CHARS = 64
MAX_INTEGER_BITS = 1024

_COMMA_NUMBER_RE = re.compile(r"^-?\d{1,3}(?:,\d{3})+(?:\.\d+)?$")

SCHEMAS = {
    KIND_CORRIDOR: {
        "required": ("corridor_id", "corridor_name", "road_status"),
        "optional": (
            "segment_id", "closure_status", "risk_level",
            "corridor_latitude", "corridor_longitude", "effective_at",
        ),
        "identity": "corridor_id+segment_id+effective_at",
    },
    KIND_SITE: {
        "required": ("site_id", "site_name"),
        "optional": (
            "site_address", "site_region", "site_latitude", "site_longitude",
        ),
        "identity": "site_id",
    },
    KIND_FUEL: {
        "required": tuple(fuel_ingestion.TEMPLATE_HEADER[:6]),
        "optional": tuple(fuel_ingestion.TEMPLATE_HEADER[6:]),
        "identity": "site_id+measured_at",
    },
}


class ImportValidationError(ValueError):
    """Invalid import-validation request/configuration with a static message."""

    status = 422
    code = "import_validation_error"

    def __init__(self, message, *, code=None, status=None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status


class ImportScopeError(ImportValidationError):
    """Missing/invalid authenticated tenant scope."""

    status = 403
    code = "tenant_scope_required"


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _has_control(value):
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _validate_tenant_id(tenant_id):
    if (
        not isinstance(tenant_id, str)
        or not tenant_id
        or len(tenant_id) > MAX_TENANT_ID_LENGTH
        or tenant_id != tenant_id.strip()
        or any(ord(char) < 32 or ord(char) == 127 or char.isspace() for char in tenant_id)
    ):
        raise ImportScopeError("A valid authenticated tenant_id is required")
    return tenant_id


def _validate_kind(kind):
    if not isinstance(kind, str) or kind not in SUPPORTED_KINDS:
        raise ImportValidationError("Unsupported import kind")
    return kind


def _normalise_caps(max_bytes, max_rows):
    if max_bytes is None:
        max_bytes = MAX_IMPORT_BYTES
    if not _is_int(max_bytes) or not (1 <= max_bytes <= MAX_IMPORT_BYTES):
        raise ImportValidationError(
            f"max_bytes must be an integer from 1 to {MAX_IMPORT_BYTES}")
    if max_rows is None:
        max_rows = MAX_IMPORT_ROWS
    if not _is_int(max_rows) or not (1 <= max_rows <= MAX_IMPORT_ROWS):
        raise ImportValidationError(
            f"max_rows must be an integer from 1 to {MAX_IMPORT_ROWS}")
    return max_bytes, max_rows


def _present(row, field):
    if field not in row:
        return False
    value = row.get(field)
    if value is None:
        return False
    if isinstance(value, str) and not value.strip():
        return False
    return True


def _clean_text(value, field, errors, *, required=False, max_chars=MAX_FIELD_CHARS):
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            errors.append(f"{field} is missing")
        return None
    if not isinstance(value, str):
        errors.append(f"{field} must be text")
        return None
    try:
        value.encode("utf-8")
    except UnicodeError:
        errors.append(f"{field} must be valid UTF-8 text")
        return None
    if len(value) > MAX_FIELD_CHARS or _has_control(value):
        errors.append(f"{field} contains unsupported control characters or is too long")
        return None
    cleaned = value.strip()
    if not cleaned:
        if required:
            errors.append(f"{field} is missing")
        return None
    if len(cleaned) > max_chars:
        errors.append(f"{field} must be at most {max_chars} characters")
        return None
    return cleaned


def _clean_identifier(value, field, errors, *, required=False):
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            errors.append(f"{field} is missing")
        return None
    if not isinstance(value, str):
        errors.append(f"{field} must be text")
        return None
    cleaned = value.strip()
    try:
        cleaned.encode("utf-8")
    except UnicodeError:
        errors.append(f"{field} must be valid UTF-8 text")
        return None
    if (
        not cleaned
        or len(cleaned) > MAX_IDENTIFIER_CHARS
        or cleaned[0] in "=+-@'"
        or _has_control(cleaned)
    ):
        errors.append(
            f"{field} must be at most {MAX_IDENTIFIER_CHARS} characters "
            "without formula prefixes or control characters")
        return None
    return cleaned


def _clean_number(value, field, errors, *, required=False, minimum=None,
                  maximum=None, positive=False):
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            errors.append(f"{field} is missing")
        return None
    if isinstance(value, bool):
        errors.append(f"{field} must be a number")
        return None
    if isinstance(value, (int, float)):
        if isinstance(value, int) and value.bit_length() > MAX_INTEGER_BITS:
            errors.append(f"{field} must be a finite number")
            return None
        raw = str(value)
    elif isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeError:
            errors.append(f"{field} must be valid UTF-8 text")
            return None
        raw = value.strip()
    else:
        errors.append(f"{field} must be a number")
        return None
    if not raw:
        if required:
            errors.append(f"{field} is missing")
        return None
    if "_" in raw or ("," in raw and not _COMMA_NUMBER_RE.fullmatch(raw)):
        errors.append(f"{field} must be a number")
        return None
    try:
        number = float(raw.replace(",", ""))
    except (ValueError, OverflowError):
        errors.append(f"{field} must be a number")
        return None
    if not math.isfinite(number):
        errors.append(f"{field} must be a finite number")
        return None
    if positive and number <= 0:
        errors.append(f"{field} must be positive")
        return None
    if minimum is not None and number < minimum:
        errors.append(f"{field} must be between {minimum} and {maximum}")
        return None
    if maximum is not None and number > maximum:
        errors.append(f"{field} must be between {minimum} and {maximum}")
        return None
    return number


def _clean_instant(value, field, errors, *, required=False):
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            errors.append(f"{field} is missing")
        return None
    if not isinstance(value, str):
        errors.append(f"{field} is not a valid ISO timestamp with timezone")
        return None
    cleaned = value.strip()
    try:
        cleaned.encode("utf-8")
    except UnicodeError:
        errors.append(f"{field} must be valid UTF-8 text")
        return None
    try:
        if "T" not in cleaned:
            raise ValueError
        parsed = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError
        parsed = parsed.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError, AttributeError):
        errors.append(f"{field} is not a valid ISO timestamp with timezone")
        return None
    return parsed.isoformat(timespec="microseconds")


def _lat_lon(row, lat_field, lon_field, errors):
    lat_present = _present(row, lat_field)
    lon_present = _present(row, lon_field)
    if lat_present != lon_present:
        errors.append(f"{lat_field} and {lon_field} must be given together")
    latitude = _clean_number(
        row.get(lat_field), lat_field, errors, required=False,
        minimum=-90, maximum=90)
    longitude = _clean_number(
        row.get(lon_field), lon_field, errors, required=False,
        minimum=-180, maximum=180)
    return latitude, longitude


def _allowed_fields(kind):
    schema = SCHEMAS[kind]
    return set(schema["required"]) | set(schema["optional"])


def _validate_corridor_row(row):
    errors = []
    corridor_id = _clean_identifier(
        row.get("corridor_id"), "corridor_id", errors, required=True)
    corridor_name = _clean_text(
        row.get("corridor_name"), "corridor_name", errors,
        required=True, max_chars=MAX_NAME_CHARS)
    road_status = _clean_text(
        row.get("road_status"), "road_status", errors,
        required=True, max_chars=MAX_STATUS_CHARS)
    segment_id = _clean_identifier(
        row.get("segment_id"), "segment_id", errors, required=False)
    closure_status = _clean_text(
        row.get("closure_status"), "closure_status", errors,
        required=False, max_chars=MAX_STATUS_CHARS)
    risk_level = _clean_text(
        row.get("risk_level"), "risk_level", errors,
        required=False, max_chars=MAX_STATUS_CHARS)
    latitude, longitude = _lat_lon(
        row, "corridor_latitude", "corridor_longitude", errors)
    effective_at = _clean_instant(
        row.get("effective_at"), "effective_at", errors, required=False)
    if errors:
        return None, errors
    return {
        "corridor_id": corridor_id,
        "corridor_name": corridor_name,
        "segment_id": segment_id,
        "road_status": road_status,
        "closure_status": closure_status,
        "risk_level": risk_level,
        "corridor_latitude": latitude,
        "corridor_longitude": longitude,
        "effective_at": effective_at,
    }, []


def _validate_site_row(row):
    errors = []
    site_id = _clean_identifier(
        row.get("site_id"), "site_id", errors, required=True)
    site_name = _clean_text(
        row.get("site_name"), "site_name", errors,
        required=True, max_chars=MAX_NAME_CHARS)
    site_address = _clean_text(
        row.get("site_address"), "site_address", errors,
        required=False, max_chars=MAX_ADDRESS_CHARS)
    site_region = _clean_text(
        row.get("site_region"), "site_region", errors,
        required=False, max_chars=MAX_REGION_CHARS)
    latitude, longitude = _lat_lon(
        row, "site_latitude", "site_longitude", errors)
    if errors:
        return None, errors
    return {
        "site_id": site_id,
        "site_name": site_name,
        "site_address": site_address,
        "site_region": site_region,
        "site_latitude": latitude,
        "site_longitude": longitude,
    }, []


def _validate_row(kind, row):
    if not isinstance(row, Mapping):
        return None, ["row must be an object"]
    allowed = _allowed_fields(kind)
    for key in row.keys():
        if not isinstance(key, str) or key not in allowed:
            return None, ["unknown field(s)"]
    if kind == KIND_CORRIDOR:
        return _validate_corridor_row(row)
    if kind == KIND_SITE:
        return _validate_site_row(row)
    filtered = {key: row.get(key) for key in fuel_ingestion.TEMPLATE_HEADER
                if key in row}
    reading, errors = fuel_ingestion.validate_reading(filtered)
    if errors:
        return None, errors
    return reading, []


def _identifier_value(value):
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    try:
        cleaned.encode("utf-8")
    except UnicodeError:
        return None
    if (
        not cleaned
        or len(cleaned) > MAX_IDENTIFIER_CHARS
        or cleaned[0] in "=+-@'"
        or _has_control(cleaned)
    ):
        return None
    return cleaned


def _instant_value(value):
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    try:
        if "T" not in cleaned:
            return None
        parsed = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except (ValueError, TypeError, OverflowError, AttributeError):
        return None


def _identity_for_record(kind, row):
    if not isinstance(row, Mapping):
        return None
    if kind == KIND_SITE:
        site_id = _identifier_value(row.get("site_id"))
        return (site_id,) if site_id is not None else None
    if kind == KIND_CORRIDOR:
        corridor_id = _identifier_value(row.get("corridor_id"))
        if corridor_id is None:
            return None
        segment_raw = row.get("segment_id")
        if segment_raw is None or (isinstance(segment_raw, str) and not segment_raw.strip()):
            segment_id = ""
        else:
            segment_id = _identifier_value(segment_raw)
            if segment_id is None:
                return None
        effective_raw = row.get("effective_at")
        if effective_raw is None or (isinstance(effective_raw, str) and not effective_raw.strip()):
            effective_at = None
        else:
            effective_at = _instant_value(effective_raw)
            if effective_at is None:
                return None
        return (corridor_id, segment_id, effective_at)
    site_id = _identifier_value(row.get("site_id"))
    measured_at = _instant_value(row.get("measured_at"))
    if site_id is None or measured_at is None:
        return None
    return (site_id, measured_at)


def _existing_identity_set(kind, tenant_id, existing_records):
    if existing_records is None:
        return set()
    if isinstance(existing_records, (str, bytes, bytearray, Mapping)):
        raise ImportValidationError("existing_records must be an iterable of objects")
    try:
        iterator = iter(existing_records)
    except TypeError:
        raise ImportValidationError("existing_records must be an iterable of objects") from None
    identities = set()
    for record in iterator:
        if not isinstance(record, Mapping):
            continue
        if record.get("tenant_id") != tenant_id:
            continue
        identity = _identity_for_record(kind, record)
        if identity is not None:
            identities.add(identity)
    return identities


def _result(*, kind, tenant_id, file_bytes, row_count, valid_rows, errors,
            duplicates, max_bytes, max_rows):
    commit_ready = bool(valid_rows) and not errors and not duplicates
    return {
        "dry_run": True,
        "commit_performed": False,
        "writes_performed": 0,
        "no_partial_commit": True,
        "commit_ready": commit_ready,
        "status": "valid" if commit_ready else "invalid",
        "schema_version": SCHEMA_VERSION,
        "kind": kind,
        "tenant_id": tenant_id,
        "file_bytes": int(file_bytes),
        "row_count": int(row_count),
        "valid_row_count": len(valid_rows),
        "error_count": len(errors),
        "duplicate_count": len(duplicates),
        "valid_rows": deepcopy(valid_rows),
        "committable_rows": deepcopy(valid_rows) if commit_ready else [],
        "errors": deepcopy(errors),
        "duplicates": deepcopy(duplicates),
        "limits": {"max_bytes": max_bytes, "max_rows": max_rows},
    }


def _file_error_result(kind, tenant_id, message, *, file_bytes, max_bytes, max_rows,
                       line=0):
    return _result(
        kind=kind, tenant_id=tenant_id, file_bytes=file_bytes, row_count=0,
        valid_rows=[], errors=[{"line": line, "errors": [message]}],
        duplicates=[], max_bytes=max_bytes, max_rows=max_rows)


def _record_valid_row(kind, normalized, line, valid_rows, errors, duplicates,
                      seen, existing_keys):
    identity = _identity_for_record(kind, normalized)
    label = SCHEMAS[kind]["identity"]
    if identity is None:
        errors.append({"line": line,
                       "errors": ["row could not be normalized for duplicate detection"]})
        return
    if identity in seen:
        first_line = seen[identity]
        duplicates.append({
            "line": line, "duplicate_of_line": first_line,
            "existing": False, "identity": label,
        })
        errors.append({
            "line": line,
            "errors": [f"duplicate {kind} record in import (first at line {first_line})"],
        })
        return
    if identity in existing_keys:
        duplicates.append({
            "line": line, "duplicate_of_line": None,
            "existing": True, "identity": label,
        })
        errors.append({
            "line": line,
            "errors": [f"duplicate {kind} record already exists for this tenant"],
        })
        return
    seen[identity] = line
    valid_rows.append(normalized)


def validate_import_csv(payload, *, kind, tenant_id, existing_records=None,
                        max_bytes=None, max_rows=None):
    """Validate a corridor/site/fuel CSV dry-run and return tenant-scoped result."""
    kind = _validate_kind(kind)
    tenant_id = _validate_tenant_id(tenant_id)
    max_bytes, max_rows = _normalise_caps(max_bytes, max_rows)
    existing_keys = _existing_identity_set(kind, tenant_id, existing_records)

    if isinstance(payload, (bytes, bytearray)):
        size = len(payload)
        if size > max_bytes:
            return _file_error_result(
                kind, tenant_id, f"file is larger than {max_bytes} bytes",
                file_bytes=size, max_bytes=max_bytes, max_rows=max_rows)
        try:
            text = bytes(payload).decode("utf-8")
        except UnicodeDecodeError:
            return _file_error_result(
                kind, tenant_id, "file must be valid UTF-8 text",
                file_bytes=size, max_bytes=max_bytes, max_rows=max_rows)
    elif isinstance(payload, str):
        try:
            encoded = payload.encode("utf-8")
        except UnicodeError:
            return _file_error_result(
                kind, tenant_id, "file must be valid UTF-8 text",
                file_bytes=0, max_bytes=max_bytes, max_rows=max_rows)
        size = len(encoded)
        if size > max_bytes:
            return _file_error_result(
                kind, tenant_id, f"file is larger than {max_bytes} bytes",
                file_bytes=size, max_bytes=max_bytes, max_rows=max_rows)
        text = payload
    else:
        return _file_error_result(
            kind, tenant_id, "CSV payload must be text or bytes",
            file_bytes=0, max_bytes=max_bytes, max_rows=max_rows)

    if not text.strip():
        return _file_error_result(
            kind, tenant_id, "file is empty",
            file_bytes=size, max_bytes=max_bytes, max_rows=max_rows)
    text = text.lstrip("\ufeff")
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        header_fields = next(reader, None)
    except csv.Error:
        return _file_error_result(
            kind, tenant_id, "malformed CSV header",
            file_bytes=size, max_bytes=max_bytes, max_rows=max_rows, line=1)
    if header_fields is None:
        return _file_error_result(
            kind, tenant_id, "no header row found",
            file_bytes=size, max_bytes=max_bytes, max_rows=max_rows, line=1)
    header = [h.strip() for h in header_fields]
    if len(header) != len(set(header)) or "" in header:
        return _file_error_result(
            kind, tenant_id, "duplicate or empty column names",
            file_bytes=size, max_bytes=max_bytes, max_rows=max_rows, line=1)
    schema = SCHEMAS[kind]
    required = schema["required"]
    allowed = set(required) | set(schema["optional"])
    missing = [field for field in required if field not in header]
    if missing:
        message = f"missing column(s): {', '.join(missing)} — use the {kind} template"
        return _file_error_result(
            kind, tenant_id, message,
            file_bytes=size, max_bytes=max_bytes, max_rows=max_rows, line=1)
    if any(column not in allowed for column in header):
        message = f"unknown column(s) — use the {kind} template"
        return _file_error_result(
            kind, tenant_id, message,
            file_bytes=size, max_bytes=max_bytes, max_rows=max_rows, line=1)

    data_rows = 0
    valid_rows = []
    errors = []
    duplicates = []
    seen = {}
    while True:
        line = reader.line_num + 1
        try:
            raw = next(reader)
        except StopIteration:
            break
        except csv.Error:
            errors.append({"line": line,
                           "errors": ["malformed CSV row or field too large"]})
            break
        if not any(cell.strip() for cell in raw):
            continue
        data_rows += 1
        if data_rows > max_rows:
            errors.append({"line": line,
                           "errors": [f"more than {max_rows} rows; split the file"]})
            break
        if len(raw) != len(header):
            errors.append({
                "line": line,
                "errors": ["row has a different number of fields than the header"],
            })
            continue
        row = dict(zip(header, raw))
        normalized, row_errors = _validate_row(kind, row)
        if row_errors:
            errors.append({"line": line, "errors": row_errors})
            continue
        _record_valid_row(
            kind, normalized, line, valid_rows, errors, duplicates, seen,
            existing_keys)
    if data_rows == 0 and not errors:
        errors.append({"line": 1,
                       "errors": ["file has no data rows — add at least one row"]})
    return _result(
        kind=kind, tenant_id=tenant_id, file_bytes=size, row_count=data_rows,
        valid_rows=valid_rows, errors=errors, duplicates=duplicates,
        max_bytes=max_bytes, max_rows=max_rows)


def _estimate_row_bytes(row):
    try:
        value = dict(row) if isinstance(row, Mapping) else row
        return len(json.dumps(
            value, sort_keys=True, default=str, ensure_ascii=False,
            allow_nan=False).encode("utf-8"))
    except (TypeError, ValueError, OverflowError, UnicodeError):
        try:
            return len(repr(row).encode("utf-8", "replace"))
        except Exception:
            return 0


def validate_import_rows(rows, *, kind, tenant_id, existing_records=None,
                         max_bytes=None, max_rows=None):
    """Validate programmatic mapping rows with the same dry-run result contract.

    Row line numbers start at 2 (implicit header line 1). ``file_bytes`` is a
    canonical JSON UTF-8 byte estimate used for the same size cap; the result
    still never writes or mutates input.
    """
    kind = _validate_kind(kind)
    tenant_id = _validate_tenant_id(tenant_id)
    max_bytes, max_rows = _normalise_caps(max_bytes, max_rows)
    existing_keys = _existing_identity_set(kind, tenant_id, existing_records)
    if rows is None:
        rows = []
    if isinstance(rows, (str, bytes, bytearray, Mapping)):
        return _file_error_result(
            kind, tenant_id, "rows must be an iterable of objects",
            file_bytes=0, max_bytes=max_bytes, max_rows=max_rows)
    try:
        iterator = iter(rows)
    except TypeError:
        return _file_error_result(
            kind, tenant_id, "rows must be an iterable of objects",
            file_bytes=0, max_bytes=max_bytes, max_rows=max_rows)

    data_rows = 0
    file_bytes = 0
    valid_rows = []
    errors = []
    duplicates = []
    seen = {}
    for row in iterator:
        line = data_rows + 2
        data_rows += 1
        if data_rows > max_rows:
            errors.append({"line": line,
                           "errors": [f"more than {max_rows} rows; split the file"]})
            break
        file_bytes += _estimate_row_bytes(row)
        if file_bytes > max_bytes:
            errors.append({
                "line": 0,
                "errors": [f"import is larger than {max_bytes} bytes"],
            })
            break
        normalized, row_errors = _validate_row(kind, row)
        if row_errors:
            errors.append({"line": line, "errors": row_errors})
            continue
        _record_valid_row(
            kind, normalized, line, valid_rows, errors, duplicates, seen,
            existing_keys)
    if data_rows == 0 and not errors:
        errors.append({"line": 1,
                       "errors": ["file has no data rows — add at least one row"]})
    return _result(
        kind=kind, tenant_id=tenant_id, file_bytes=file_bytes,
        row_count=data_rows, valid_rows=valid_rows, errors=errors,
        duplicates=duplicates, max_bytes=max_bytes, max_rows=max_rows)


def validate_import(kind, payload, *, tenant_id, existing_records=None,
                    max_bytes=None, max_rows=None):
    """Convenience wrapper: text/bytes -> CSV; other iterables -> mapping rows."""
    kind = _validate_kind(kind)
    if isinstance(payload, (str, bytes, bytearray)):
        return validate_import_csv(
            payload, kind=kind, tenant_id=tenant_id,
            existing_records=existing_records,
            max_bytes=max_bytes, max_rows=max_rows)
    return validate_import_rows(
        payload, kind=kind, tenant_id=tenant_id,
        existing_records=existing_records,
        max_bytes=max_bytes, max_rows=max_rows)

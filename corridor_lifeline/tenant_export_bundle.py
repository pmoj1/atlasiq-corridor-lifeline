"""Tenant-scoped pilot data export bundle (A297).

Audit of existing stores before adding this module (2026-12-21):
- ``PilotStore`` (``pilot_data.py``) keeps tenant-scoped readings in
  ``pilot_readings`` and hash-chained audit rows in ``pilot_audit``. Its
  ``export_readings(tenant_id)`` and ``list_audit(tenant_id, limit, offset)``
  queries filter by ``tenant_id``; readings can be rendered with the existing
  ``fuel_ingestion.export_csv`` template/formula-neutralizing helper.
- ``FeedbackStore`` (``feedback_loop.py``) shares ``pilot.sqlite3`` and stores
  ``pilot_feedback`` rows; ``list_feedback(tenant_id, limit=..., offset=...)``
  is tenant-scoped.
- ``DocumentIngestionService`` (``pilot_document_ingestion.py``) is an
  in-memory tenant-scoped registry whose ``list_uploads(tenant_id)`` returns
  safe metadata (raw upload bytes are never persisted). ``PilotDocumentStore``
  (``pilot_document_store.py``) persists the same nested metadata shape and
  exposes paginated ``list_uploads(tenant_id, limit=..., offset=...)``; this
  module supports both and exports metadata counts/digests only, never
  extracted cell or text contents.
- ``TenantAuditLog`` (``tenant_audit.py``) is the append-only generic security
  audit store with a tenant-scoped ``query``; ``TenantAuthStore`` exposes a
  tenant-scoped ``audit_for_tenant`` view. Auth tables (``users``/``sessions``)
  hold password and session token hashes and are never queried or exported.
- ``mining_server.py`` already wires the separate single-CSV
  ``pilot_export``/``/api/pilot/export.csv`` route; this module does not edit
  that file and lists exact wiring points in the A297 DONE entry instead.

The bundle contains ``manifest.json`` plus four CSVs: ``readings.csv``,
``feedback.csv``, ``documents.csv`` and ``audit.csv``. The manifest records the
own tenant id, generation time, per-file SHA-256 checksums, byte sizes and row
counts. Generation requires an authenticated tenant principal validated by
``TenantAuthStore.require_tenant``; ``tenant_id`` is never accepted from a
caller-supplied argument. Every collected row is also checked for the own
tenant id before serialization (defense in depth), audit details are
key/text redacted for secrets/password hashes/tokens, and per-file and total
bundle size caps raise a clear ``ExportSizeLimitExceeded`` instead of silently
truncating. Generation is read-only and writes no files or audit rows; wiring
callers should record a ``data_export`` audit action like ``pilot_export``.

Stdlib only; synthetic temporary SQLite/in-memory fixtures in tests.
"""
import csv
from datetime import datetime, timezone
import hashlib
import inspect
import io
import json
import math
import re
import unicodedata

from .fuel_ingestion import export_csv as export_readings_csv

BUNDLE_FORMAT = "atlasiq-tenant-export-bundle"
BUNDLE_VERSION = 1
MANIFEST_FILENAME = "manifest.json"
READINGS_FILENAME = "readings.csv"
FEEDBACK_FILENAME = "feedback.csv"
DOCUMENTS_FILENAME = "documents.csv"
AUDIT_FILENAME = "audit.csv"
CSV_CONTENT_TYPE = "text/csv; charset=utf-8"
JSON_CONTENT_TYPE = "application/json; charset=utf-8"
DEFAULT_MAX_FILE_BYTES = 4 * 1024 * 1024
DEFAULT_MAX_TOTAL_BYTES = 8 * 1024 * 1024
PAGE_SIZE = 500
MAX_ROWS_PER_SOURCE = 100000
AUTH_AUDIT_EXPORT_LIMIT = 500
REDACTED = "[REDACTED]"

_SENSITIVE_KEY = re.compile(
    r"(?i)(password|passwd|passcode|secret|token|cookie|authorization|"
    r"credential|api[_-]?key|apikey|private[_-]?key|session|csrf|otp|bearer|signature)"
)
_SECRET_TEXT = re.compile(
    r"(?i)(?:\b(?:password|passwd|passcode|secret|token|cookie|authorization|"
    r"credential|csrf|api[_-]?key|private[_-]?key)\s*[:=])|"
    r"^\s*bearer\s+\S+|(?:^|;\s*)(?:atlasiq_pilot_session|atlasiq_session)=|"
    r"pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$[0-9a-f]+"
)

READINGS_SOURCE = "pilot_readings"
FEEDBACK_SOURCE = "pilot_feedback"
DOCUMENT_SOURCE = "document_uploads"
PILOT_AUDIT_SOURCE = "pilot_audit"
TENANT_AUDIT_SOURCE = "tenant_audit"
AUTH_AUDIT_SOURCE = "auth_audit"


class ExportBundleError(Exception):
    """Base error for tenant export bundle generation."""


class ExportSizeLimitExceeded(ExportBundleError):
    """A file or the complete bundle exceeds the configured size cap."""

    def __init__(self, name, size_bytes, limit_bytes):
        self.name = name
        self.size_bytes = size_bytes
        self.limit_bytes = limit_bytes
        label = "total bundle" if name == "bundle" else name
        super().__init__(
            "Export bundle size limit exceeded: "
            f"{label} is {size_bytes} bytes; maximum is {limit_bytes} bytes")


class ExportScopeError(ExportBundleError):
    """A store returned a row that is not scoped to the authenticated tenant."""


def _require_positive_limit(value, label):
    if type(value) is not int or value < 1:
        raise ValueError(f"{label} must be a positive integer")
    return value


def _generated_at_text(value):
    if value is None:
        parsed = datetime.now(timezone.utc)
    elif isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except (ValueError, TypeError, OverflowError):
            raise ValueError(
                "generated_at must be a timezone-aware ISO timestamp") from None
    else:
        raise ValueError("generated_at must be a timezone-aware ISO timestamp")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("generated_at must be a timezone-aware ISO timestamp")
    try:
        return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except (ValueError, OverflowError):
        raise ValueError("generated_at must be a timezone-aware ISO timestamp") from None


def _export_instant(value):
    """Render store timestamps (ISO text, datetime or numeric epoch) as UTC ISO."""
    if isinstance(value, datetime):
        parsed = value
        if parsed.tzinfo is not None and parsed.utcoffset() is not None:
            return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")
        return parsed.isoformat(timespec="microseconds")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            if math.isfinite(float(value)):
                return datetime.fromtimestamp(
                    float(value), timezone.utc).isoformat(timespec="microseconds")
        except (ValueError, OverflowError, OSError):
            pass
        return str(value)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is not None and parsed.utcoffset() is not None:
                return parsed.astimezone(
                    timezone.utc).isoformat(timespec="microseconds")
        except (ValueError, TypeError, OverflowError):
            pass
        return value
    return "" if value is None else str(value)


def _sanitize_text(value):
    if value is None:
        return ""
    text = str(value)
    return REDACTED if _SECRET_TEXT.search(text) else text


def _sanitize_value(value):
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return REDACTED if _SECRET_TEXT.search(value) else value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (list, tuple)):
        return [_sanitize_value(item) for item in value]
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            key_text = key if isinstance(key, str) else str(key)
            if _SENSITIVE_KEY.search(key_text):
                cleaned[key_text] = REDACTED
            else:
                cleaned[key_text] = _sanitize_value(item)
        return cleaned
    return _sanitize_text(str(value))


def _audit_detail_text(detail):
    if detail is None:
        return ""
    if isinstance(detail, str):
        stripped = detail.strip()
        if stripped[:1] in ("{", "["):
            try:
                parsed = json.loads(stripped)
            except (TypeError, ValueError):
                return _sanitize_text(detail)
            return json.dumps(_sanitize_value(parsed), sort_keys=True,
                              separators=(",", ":"), ensure_ascii=False,
                              allow_nan=False)
        return _sanitize_text(detail)
    try:
        cleaned = _sanitize_value(detail)
        return json.dumps(cleaned, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, OverflowError):
        return _sanitize_text(str(detail))


def _csv_safe(value):
    if value is None:
        return ""
    text = str(value)
    probe = 0
    while probe < len(text) and (
            text[probe].isspace()
            or unicodedata.category(text[probe]) in ("Cc", "Cf")):
        probe += 1
    visible = text[probe:]
    if visible[:1] in ("=", "+", "-", "@") or any(c in text for c in "\t\r\n"):
        return "'" + text
    return text


def _csv_bytes(header, rows):
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([_csv_safe(cell) for cell in row])
    return out.getvalue().encode("utf-8"), len(rows)


def _collect_pages(fetch, source):
    rows = []
    offset = 0
    while True:
        page = fetch(offset)
        if page is None:
            break
        page = list(page)
        if not page:
            break
        rows.extend(page)
        if len(rows) > MAX_ROWS_PER_SOURCE:
            raise ExportBundleError(
                f"{source} export exceeds the {MAX_ROWS_PER_SOURCE} row safety limit")
        if len(page) < PAGE_SIZE:
            break
        offset += len(page)
    return rows


def _assert_own_tenant_rows(rows, tenant_id, source):
    for row in rows:
        if not isinstance(row, dict):
            raise ExportScopeError(
                f"Export scope violation: {source} returned a non-object row; export refused")
        if row.get("tenant_id") != tenant_id:
            raise ExportScopeError(
                f"Export scope violation: {source} returned a row outside the "
                "authenticated tenant; export refused")


def _instant_sort_key(value):
    return _export_instant(value)


def _id_sort_key(value):
    text = "" if value is None else str(value)
    try:
        return (0, int(text), "")
    except (ValueError, OverflowError):
        return (1, 0, text)


def _readings_file(pilot_store, tenant_id):
    rows = list(pilot_store.export_readings(tenant_id))
    _assert_own_tenant_rows(rows, tenant_id, READINGS_SOURCE)
    rows.sort(key=lambda row: (
        _instant_sort_key(row.get("measured_at")),
        str(row.get("site_id") or ""),
        str(row.get("id") or ""),
    ))
    csv_text = export_readings_csv(rows)
    return csv_text.encode("utf-8"), len(rows)


def _feedback_file(feedback_store, tenant_id):
    if feedback_store is None:
        rows = []
    else:
        rows = _collect_pages(
            lambda offset: feedback_store.list_feedback(
                tenant_id, limit=PAGE_SIZE, offset=offset),
            FEEDBACK_SOURCE)
        _assert_own_tenant_rows(rows, tenant_id, FEEDBACK_SOURCE)
        rows.sort(key=lambda row: (
            _instant_sort_key(row.get("created_at")),
            str(row.get("id") or ""),
        ))
    header = ("feedback_id", "category", "title", "message", "status",
              "created_at", "updated_at")
    data_rows = [(
        row.get("id"), row.get("category"), row.get("title"), row.get("message"),
        row.get("status"), _export_instant(row.get("created_at")),
        _export_instant(row.get("updated_at")),
    ) for row in rows]
    return _csv_bytes(header, data_rows)


def _int_or_zero(value):
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return int(value)
    return 0


def _list_document_uploads(document_service, tenant_id):
    method = document_service.list_uploads
    try:
        parameter_names = set(inspect.signature(method).parameters)
    except (TypeError, ValueError):
        parameter_names = set()
    supports_paging = {"limit", "offset"}.issubset(parameter_names)
    if supports_paging:
        return _collect_pages(
            lambda offset: method(tenant_id, limit=PAGE_SIZE, offset=offset),
            DOCUMENT_SOURCE)
    return list(method(tenant_id))


def _documents_file(document_service, tenant_id):
    if document_service is None:
        records = []
    else:
        records = _list_document_uploads(document_service, tenant_id)
        _assert_own_tenant_rows(records, tenant_id, DOCUMENT_SOURCE)
        records.sort(key=lambda record: (
            _instant_sort_key(record.get("created_at")),
            str(record.get("upload_id") or ""),
        ))
    header = (
        "upload_id", "created_at", "filename", "extension", "format",
        "media_type", "declared_content_type", "size_bytes", "sha256",
        "extraction_supported", "requires_human_review", "applied",
        "table_count", "row_count", "column_count", "text_block_count",
        "warning_count",
    )
    data_rows = []
    for record in records:
        meta = record.get("file") if isinstance(record.get("file"), dict) else {}
        extraction = (record.get("extraction")
                      if isinstance(record.get("extraction"), dict) else {})
        tables = [table for table in (extraction.get("tables") or [])
                  if isinstance(table, dict)]
        row_count = 0
        column_count = 0
        for table in tables:
            if "row_count" in table:
                row_count += _int_or_zero(table.get("row_count"))
            elif isinstance(table.get("rows"), list):
                row_count += len(table["rows"])
            if "column_count" in table:
                column_count += _int_or_zero(table.get("column_count"))
            elif isinstance(table.get("headers"), list):
                column_count += len(table["headers"])
        if isinstance(extraction.get("text_blocks"), list):
            text_block_count = len(extraction["text_blocks"])
        elif "text_block_count" in extraction:
            text_block_count = _int_or_zero(extraction.get("text_block_count"))
        else:
            text_block_count = 0
        warnings = (extraction.get("warnings")
                    if isinstance(extraction.get("warnings"), list) else [])
        data_rows.append((
            record.get("upload_id"), _export_instant(record.get("created_at")),
            meta.get("filename"), meta.get("extension"), meta.get("format"),
            meta.get("media_type"), meta.get("declared_content_type"),
            meta.get("size_bytes"), meta.get("sha256"),
            meta.get("extraction_supported"), record.get("requires_human_review"),
            record.get("applied"), len(tables), row_count, column_count,
            text_block_count, len(warnings),
        ))
    return _csv_bytes(header, data_rows)


def _audit_record(source, record_id, at, actor, action, entity_id, detail):
    record_id_text = "" if record_id is None else str(record_id)
    return (
        _export_instant(at), source, record_id_text, _sanitize_text(actor),
        _sanitize_text(action),
        "" if entity_id is None else _sanitize_text(entity_id),
        _audit_detail_text(detail),
    )


def _audit_file(auth, pilot_store, tenant_audit_log, tenant_id):
    records = []
    pilot_rows = _collect_pages(
        lambda offset: pilot_store.list_audit(
            tenant_id, limit=PAGE_SIZE, offset=offset),
        PILOT_AUDIT_SOURCE)
    _assert_own_tenant_rows(pilot_rows, tenant_id, PILOT_AUDIT_SOURCE)
    for row in pilot_rows:
        records.append(_audit_record(
            PILOT_AUDIT_SOURCE, row.get("id"), row.get("at"), row.get("actor"),
            row.get("action"), row.get("entity_id"), row.get("detail")))
    if tenant_audit_log is not None:
        tenant_rows = _collect_pages(
            lambda offset: tenant_audit_log.query(
                tenant_id, limit=PAGE_SIZE, offset=offset),
            TENANT_AUDIT_SOURCE)
        _assert_own_tenant_rows(tenant_rows, tenant_id, TENANT_AUDIT_SOURCE)
        for row in tenant_rows:
            records.append(_audit_record(
                TENANT_AUDIT_SOURCE, row.get("id"), row.get("at"), row.get("actor"),
                row.get("action"), row.get("entity_id"), row.get("detail")))
    auth_rows = list(auth.audit_for_tenant(
        tenant_id, limit=AUTH_AUDIT_EXPORT_LIMIT))
    _assert_own_tenant_rows(auth_rows, tenant_id, AUTH_AUDIT_SOURCE)
    for row in auth_rows:
        records.append(_audit_record(
            AUTH_AUDIT_SOURCE, "", row.get("at"), row.get("user_id"),
            row.get("event"), "", row.get("detail")))
    records.sort(key=lambda record: (
        record[0], record[1], _id_sort_key(record[2])))
    header = ("source", "record_id", "at", "actor", "action", "entity_id", "detail")
    data_rows = [
        (record[1], record[2], record[0], record[3], record[4], record[5], record[6])
        for record in records
    ]
    return _csv_bytes(header, data_rows)


def _sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def build_tenant_export_bundle(
        principal, *, auth, pilot_store, feedback_store=None, document_service=None,
        tenant_audit_log=None, generated_at=None,
        max_file_bytes=DEFAULT_MAX_FILE_BYTES,
        max_total_bytes=DEFAULT_MAX_TOTAL_BYTES):
    """Build an own-tenant export bundle in memory.

    ``principal`` must be an authenticated pilot principal whose user/tenant
    membership is verified by ``auth.require_tenant``. The tenant id is taken
    only from that validated principal. Returns ``{"manifest", "files",
    "manifest_sha256"}`` where ``files`` maps each filename (including
    ``manifest.json``) to UTF-8 bytes. Raises ``ExportSizeLimitExceeded`` when
    any CSV exceeds ``max_file_bytes`` or the complete bundle (including the
    manifest) exceeds ``max_total_bytes``; raises ``ExportScopeError`` if any
    source row is not scoped to the authenticated tenant.
    """
    max_file_bytes = _require_positive_limit(max_file_bytes, "max_file_bytes")
    max_total_bytes = _require_positive_limit(max_total_bytes, "max_total_bytes")
    generated_text = _generated_at_text(generated_at)
    if auth is None or not hasattr(auth, "require_tenant"):
        raise ValueError("auth TenantAuthStore is required for tenant export")
    requested_tenant = (principal.get("tenant_id")
                        if isinstance(principal, dict) else None)
    validated = auth.require_tenant(principal, requested_tenant)
    tenant_id = validated.get("tenant_id") if isinstance(validated, dict) else None
    if not isinstance(tenant_id, str) or not tenant_id:
        raise ExportScopeError("Authenticated tenant principal is required for export")

    readings_data, readings_count = _readings_file(pilot_store, tenant_id)
    feedback_data, feedback_count = _feedback_file(feedback_store, tenant_id)
    documents_data, documents_count = _documents_file(document_service, tenant_id)
    audit_data, audit_count = _audit_file(
        auth, pilot_store, tenant_audit_log, tenant_id)

    payload = {
        READINGS_FILENAME: (readings_data, readings_count),
        FEEDBACK_FILENAME: (feedback_data, feedback_count),
        DOCUMENTS_FILENAME: (documents_data, documents_count),
        AUDIT_FILENAME: (audit_data, audit_count),
    }
    file_entries = []
    for name in (READINGS_FILENAME, FEEDBACK_FILENAME, DOCUMENTS_FILENAME, AUDIT_FILENAME):
        data, row_count = payload[name]
        if len(data) > max_file_bytes:
            raise ExportSizeLimitExceeded(name, len(data), max_file_bytes)
        file_entries.append({
            "name": name,
            "content_type": CSV_CONTENT_TYPE,
            "size_bytes": len(data),
            "sha256": _sha256_hex(data),
            "row_count": row_count,
        })
    total_payload_bytes = sum(entry["size_bytes"] for entry in file_entries)
    manifest = {
        "format": BUNDLE_FORMAT,
        "version": BUNDLE_VERSION,
        "tenant_id": tenant_id,
        "generated_at": generated_text,
        "checksum_algorithm": "sha256",
        "manifest_file": MANIFEST_FILENAME,
        "files": file_entries,
        "counts": {
            "readings": readings_count,
            "feedback": feedback_count,
            "documents": documents_count,
            "audit": audit_count,
        },
        "total_payload_bytes": total_payload_bytes,
        "limits": {
            "max_file_bytes": max_file_bytes,
            "max_total_bytes": max_total_bytes,
        },
        "source_notes": {
            "auth_audit": (
                f"up to {AUTH_AUDIT_EXPORT_LIMIT} most recent own-tenant entries "
                "via TenantAuthStore.audit_for_tenant"
            ),
            "audit_redaction": (
                "sensitive detail keys/text and password-hash patterns are "
                "redacted; users/sessions credentials are never exported"
            ),
        },
    }
    try:
        manifest_bytes = (
            json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False,
                       allow_nan=False) + "\n").encode("utf-8")
    except (TypeError, ValueError, OverflowError) as error:
        raise ExportBundleError(
            f"Export manifest could not be serialized safely: {error}") from None
    total_bundle_bytes = total_payload_bytes + len(manifest_bytes)
    if total_bundle_bytes > max_total_bytes:
        raise ExportSizeLimitExceeded("bundle", total_bundle_bytes, max_total_bytes)
    files = {
        READINGS_FILENAME: readings_data,
        FEEDBACK_FILENAME: feedback_data,
        DOCUMENTS_FILENAME: documents_data,
        AUDIT_FILENAME: audit_data,
        MANIFEST_FILENAME: manifest_bytes,
    }
    return {
        "manifest": manifest,
        "manifest_sha256": _sha256_hex(manifest_bytes),
        "files": files,
    }


__all__ = [
    "BUNDLE_FORMAT",
    "BUNDLE_VERSION",
    "MANIFEST_FILENAME",
    "READINGS_FILENAME",
    "FEEDBACK_FILENAME",
    "DOCUMENTS_FILENAME",
    "AUDIT_FILENAME",
    "CSV_CONTENT_TYPE",
    "JSON_CONTENT_TYPE",
    "DEFAULT_MAX_FILE_BYTES",
    "DEFAULT_MAX_TOTAL_BYTES",
    "PAGE_SIZE",
    "MAX_ROWS_PER_SOURCE",
    "AUTH_AUDIT_EXPORT_LIMIT",
    "REDACTED",
    "ExportBundleError",
    "ExportSizeLimitExceeded",
    "ExportScopeError",
    "build_tenant_export_bundle",
]

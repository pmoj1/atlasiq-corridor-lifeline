"""Pilot document-upload ingestion backend (A289).

This is the backend-only pipeline for pilot spreadsheet/Word/PDF uploads:

1. ``validate_upload`` performs safe file validation before any parser sees
   bytes: strict file-name checks, format/content-type allow-lists, byte-size
   limits, executable/archive signature rejection (including generic ZIPs,
   gzip/bzip2/xz/7z/rar/tar/OLE legacy binaries, MZ/ELF/Mach-O/scripts), and
   macro/activeX/embedded-content rejection for OOXML packages.  Generic
   archives are never unpacked.  A SHA-256 digest and safe metadata are
   returned; raw bytes are not stored by the ingestion service.
2. ``extract_document`` extracts text and tables natively using only the
   Python standard library:
   * CSV via ``csv`` (UTF-8/BOM, comma/semicolon/tab/pipe delimiter, max 500
     data rows, max 50 columns);
   * XLSX via ``zipfile`` + ``xml.etree.ElementTree`` (shared/inline strings,
     raw numeric/boolean/error/cached-formula cell values preserved as stored,
     no date/style coercion, multiple worksheets);
   * DOCX via ``zipfile`` + ``xml.etree.ElementTree`` (body paragraphs and
     table cells; headers/footers/images are not extracted).
   No third-party parser is imported and no package is installed.  The repo
   lock lists ``openpyxl`` but not ``python-docx``/a PDF parser; this module is
   deliberately stdlib-only so it works in the base runtime as well.  PDF
   files are safely validated (header and active-content checks) but extraction
   raises ``UnsupportedDocumentError`` with code ``unsupported_document_type``
   and a clear message because no PDF parser dependency is declared here.
   Missing/blank cells stay blank and cached formula-less cells are left blank
   with a warning; no values are invented or defaulted.
3. ``propose_column_mappings`` proposes canonical site/tank (runway), fleet
   and corridor field mappings from column headers with a confidence score.
   It is header-based and returns mapping metadata only: it never returns
   filled/defaulted cells and never writes to any domain store.  Unmapped
   columns, ambiguous/conflicting columns, low-confidence fuzzy matches and
   missing required destination fields are explicitly flagged for human
   review; ambiguous columns never pick a target silently.
4. ``DocumentIngestionService`` is a tenant-scoped in-memory registry for
   validated upload results.  Every call requires a ``tenant_id`` supplied by
   the authenticated caller (never from a file column or payload).  Records
   are keyed by ``(tenant_id, upload_id)``; lookups/deletes search only the
   caller's tenant, so cross-tenant access and listing leakage are impossible.
   No HTTP/frontend/UI code is added here; a future route must call this
   service with the authenticated session tenant.

Hard limits: backend/docs-test scope only, no deployment/DNS/secrets/spending/
signups/provider calls/package installs, no email or buyer contact, no invented
customers/prices/licences; pilot readiness remains **NOT YET READY FOR PILOTS**.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
import csv
import hashlib
import io
import posixpath
import re
import secrets
import stat
import threading
import unicodedata
from typing import Any
import xml.etree.ElementTree as ET
import zipfile
import zlib


# ---------------------------------------------------------------------------
# Limits and allow-lists
# ---------------------------------------------------------------------------

MAX_UPLOAD_BYTES = 1_000_000
MAX_FILENAME_LENGTH = 255
MAX_ROWS = 500
MAX_COLUMNS = 50
MAX_TABLES = 20
MAX_CELL_CHARS = 32_768
MAX_ZIP_MEMBERS = 500
MAX_ZIP_UNCOMPRESSED_BYTES = 8_000_000
MAX_UPLOADS_PER_TENANT = 100

ALLOWED_FORMATS = {
    ".csv": "csv",
    ".xlsx": "xlsx",
    ".docx": "docx",
    ".pdf": "pdf",
}
EXTRACTION_SUPPORTED_FORMATS = frozenset({"csv", "xlsx", "docx"})
MEDIA_TYPES = {
    "csv": frozenset({
        "text/csv", "application/csv", "text/plain", "application/octet-stream",
    }),
    "xlsx": frozenset({
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/octet-stream",
    }),
    "docx": frozenset({
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/octet-stream",
    }),
    "pdf": frozenset({"application/pdf", "application/octet-stream"}),
}
DEFAULT_MEDIA_TYPES = {
    "csv": "text/csv",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
}

_EXECUTABLE_EXTENSIONS = frozenset({
    ".exe", ".dll", ".so", ".dylib", ".bin", ".com", ".bat", ".cmd",
    ".msi", ".scr", ".ps1", ".sh", ".bash", ".zsh", ".py", ".pyw", ".js",
    ".mjs", ".cjs", ".jar", ".war", ".apk", ".app", ".dmg", ".vbs", ".wsf",
    ".php", ".pl", ".rb", ".class", ".elf",
})
_ARCHIVE_EXTENSIONS = frozenset({
    ".zip", ".tar", ".gz", ".tgz", ".bz2", ".tbz2", ".xz", ".txz", ".7z",
    ".rar", ".iso", ".cab", ".arj", ".lz", ".zst", ".lz4", ".ace",
})
_UNSAFE_OFFICE_EXTENSIONS = frozenset({
    ".doc", ".xls", ".ppt", ".xlsm", ".xlsb", ".xlam", ".xltm", ".docm",
    ".dotm", ".pptm", ".potm", ".ppam",
})
_BLOCKED_NAME_PARTS = _EXECUTABLE_EXTENSIONS | _ARCHIVE_EXTENSIONS | _UNSAFE_OFFICE_EXTENSIONS

_EXECUTABLE_MAGICS = (
    b"MZ",
    b"\x7fELF",
    b"\xfe\xed\xfa\xce",
    b"\xce\xfa\xed\xfe",
    b"\xfe\xed\xfa\xcf",
    b"\xcf\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",
)
_ARCHIVE_MAGICS = (
    b"\x1f\x8b",          # gzip
    b"BZh",               # bzip2
    b"\xfd7zXZ\x00",      # xz
    b"7z\xbc\xaf\x27\x1c",  # 7z
    b"Rar!\x1a\x07",      # rar
    b"\x28\xb5\x2f\xfd",  # zstd
    b"\x04\x22\x4d\x18",  # lz4
)
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ZIP_MAGICS = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
_PDF_ACTIVE_RE = re.compile(
    rb"/(?:JavaScript|JS|Launch|OpenAction|AA|EmbeddedFile|RichMedia|XFA)\b",
    re.IGNORECASE,
)
_CONTROL_BYTES = bytes(c for c in range(32) if c not in (9, 10, 13)) + b"\x7f"


# ---------------------------------------------------------------------------
# Errors and result containers
# ---------------------------------------------------------------------------

class DocumentIngestionError(ValueError):
    """Structured error for upload validation, extraction or tenant scope."""

    def __init__(self, code: str, message: str, *, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "status": self.status_code}


class UploadValidationError(DocumentIngestionError):
    """The upload was rejected before extraction (safe upload validation)."""


class DocumentExtractionError(DocumentIngestionError):
    """The upload passed safe validation but could not be extracted safely."""


class UnsupportedDocumentError(DocumentExtractionError):
    """A clear unsupported-type/extraction error (currently PDF)."""


class TenantScopeError(DocumentIngestionError):
    """The caller did not supply a valid authenticated tenant scope."""


@dataclass
class ValidatedUpload:
    filename: str
    safe_filename: str
    extension: str
    format: str
    media_type: str
    declared_content_type: str | None
    size_bytes: int
    sha256: str
    extraction_supported: bool
    # Raw bytes are kept only transiently in this in-memory object so extraction
    # can run without a second read; to_dict() and the ingestion service never
    # expose or persist them.
    content: bytes = field(default=b"", repr=False, compare=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "filename": self.safe_filename,
            "extension": self.extension,
            "format": self.format,
            "media_type": self.media_type,
            "declared_content_type": self.declared_content_type,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "extraction_supported": self.extraction_supported,
        }


@dataclass
class ExtractedTable:
    name: str
    headers: list[str]
    rows: list[list[str]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "headers": list(self.headers),
            "rows": [list(row) for row in self.rows],
            "row_count": len(self.rows),
            "column_count": len(self.headers),
        }


@dataclass
class ExtractionResult:
    format: str
    media_type: str
    filename: str
    tables: list[ExtractedTable] = field(default_factory=list)
    text_blocks: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": self.format,
            "media_type": self.media_type,
            "filename": self.filename,
            "tables": [table.to_dict() for table in self.tables],
            "text_blocks": list(self.text_blocks),
            "warnings": list(self.warnings),
        }


# ---------------------------------------------------------------------------
# Safe upload validation
# ---------------------------------------------------------------------------

def _validate_filename(filename: Any) -> tuple[str, str, str]:
    if not isinstance(filename, str):
        raise UploadValidationError("invalid_filename", "filename must be text")
    if not filename or len(filename) > MAX_FILENAME_LENGTH:
        raise UploadValidationError("invalid_filename", "filename must be 1–255 characters")
    if filename != filename.strip():
        raise UploadValidationError("invalid_filename", "filename must not start or end with whitespace")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in filename):
        raise UploadValidationError("invalid_filename", "filename must not contain control characters")
    if "/" in filename or "\\" in filename or ":" in filename:
        raise UploadValidationError("invalid_filename", "filename must be a plain file name without path separators")
    if ".." in filename or filename.startswith(".") or filename.endswith("."):
        raise UploadValidationError("invalid_filename", "filename must not contain path traversal or hidden-file segments")
    if not re.fullmatch(r"[\w][\w .()\[\]-]*", filename, flags=re.UNICODE):
        raise UploadValidationError("invalid_filename", "filename contains unsupported characters")
    if "." not in filename:
        raise UploadValidationError("unsupported_file_type", "file name needs a supported extension (.csv, .xlsx, .docx or .pdf)")
    stem, ext = filename.rsplit(".", 1)
    if not stem or not ext:
        raise UploadValidationError("invalid_filename", "filename needs a name and extension")
    extension = "." + ext.lower()
    name_parts = [part.lower() for part in stem.split(".") if part]
    for part in name_parts:
        candidate = "." + part
        if candidate in _EXECUTABLE_EXTENSIONS:
            raise UploadValidationError("executable_not_allowed", "executable files are not allowed", status_code=415)
        if candidate in _ARCHIVE_EXTENSIONS:
            raise UploadValidationError("archive_not_allowed", "archive files are not allowed", status_code=415)
        if candidate in _UNSAFE_OFFICE_EXTENSIONS:
            raise UploadValidationError(
                "unsafe_document_type",
                "legacy or macro-enabled Office files are not allowed; upload macro-free .xlsx or .docx",
                status_code=415,
            )
    if extension in _EXECUTABLE_EXTENSIONS:
        raise UploadValidationError("executable_not_allowed", "executable files are not allowed", status_code=415)
    if extension in _ARCHIVE_EXTENSIONS:
        raise UploadValidationError("archive_not_allowed", "archive files are not allowed", status_code=415)
    if extension in _UNSAFE_OFFICE_EXTENSIONS:
        raise UploadValidationError(
            "unsafe_document_type",
            "legacy or macro-enabled Office files are not allowed; upload macro-free .xlsx or .docx",
            status_code=415,
        )
    fmt = ALLOWED_FORMATS.get(extension)
    if not fmt:
        raise UploadValidationError(
            "unsupported_file_type",
            "only CSV, macro-free XLSX, macro-free DOCX and PDF uploads are supported",
            status_code=415,
        )
    return filename, extension, fmt


def _normalise_content_type(content_type: Any) -> str | None:
    if content_type is None:
        return None
    if not isinstance(content_type, str):
        raise UploadValidationError("invalid_content_type", "content type must be text")
    if len(content_type) > 200 or any(ord(ch) < 32 or ord(ch) == 127 for ch in content_type):
        raise UploadValidationError("invalid_content_type", "content type is malformed")
    base = content_type.split(";", 1)[0].strip().lower()
    if not base:
        return None
    if not re.fullmatch(r"[a-z0-9!#$&^_.+-]+/[a-z0-9!#$&^_.+-]+", base):
        raise UploadValidationError("invalid_content_type", "content type is malformed")
    return base


def _ooxml_zip_error(message: str, code: str = "invalid_document") -> UploadValidationError:
    return UploadValidationError(code, message)


def _validate_ooxml_package(data: bytes, fmt: str) -> None:
    """Reject unsafe/non-OOXML ZIPs before extraction; never read macros etc."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError):
        raise _ooxml_zip_error(f"file is not a valid macro-free .{fmt} package")
    with zf:
        infos = zf.infolist()
        if not infos or len(infos) > MAX_ZIP_MEMBERS:
            raise _ooxml_zip_error("document package has too many or no files", "upload_limits_exceeded")
        total = 0
        names = set()
        for info in infos:
            name = info.filename
            if not name or "\x00" in name or "\\" in name or name.startswith("/"):
                raise _ooxml_zip_error("document package contains an unsafe member path", "archive_not_allowed")
            parts = [part for part in name.split("/") if part not in ("", ".")]
            if any(part == ".." for part in parts) or ":" in name:
                raise _ooxml_zip_error("document package contains an unsafe member path", "archive_not_allowed")
            if info.flag_bits & 0x1:
                raise _ooxml_zip_error("encrypted document packages are not allowed", "unsafe_document")
            mode = (info.external_attr >> 16) & 0xFFFF
            if mode and stat.S_ISLNK(mode):
                raise _ooxml_zip_error("document package must not contain symlinks", "archive_not_allowed")
            total += max(0, info.file_size)
            if total > MAX_ZIP_UNCOMPRESSED_BYTES:
                raise _ooxml_zip_error("document package expands beyond the safe size limit", "upload_limits_exceeded")
            if name in names:
                raise _ooxml_zip_error("document package contains duplicate member names", "archive_not_allowed")
            names.add(name)
        lower_names = {name.lower() for name in names}
        if "[Content_Types].xml" not in names:
            raise _ooxml_zip_error(f"file is not a valid macro-free .{fmt} package")
        required = "xl/workbook.xml" if fmt == "xlsx" else "word/document.xml"
        if required not in names:
            raise _ooxml_zip_error(f"file is not a valid macro-free .{fmt} package")
        forbidden_member_tokens = ("vbaproject", "activex", "embeddings", "altchunk")
        for name in lower_names:
            if any(token in name for token in forbidden_member_tokens):
                raise UploadValidationError(
                    "unsafe_document",
                    "macro-enabled, activeX or embedded-content Office files are not allowed",
                    status_code=415,
                )
        try:
            ct_bytes = zf.read("[Content_Types].xml")
        except (KeyError, zipfile.BadZipFile, RuntimeError, OSError, EOFError, zlib.error) as exc:
            raise _ooxml_zip_error("document package content-types part is unreadable") from exc
        if len(ct_bytes) > 200_000:
            raise _ooxml_zip_error("document package content-types part is too large", "upload_limits_exceeded")
        try:
            ct_text = ct_bytes.decode("utf-8", errors="strict").lower()
            ET.fromstring(ct_bytes)
        except (UnicodeDecodeError, ET.ParseError) as exc:
            raise _ooxml_zip_error("document package content-types metadata is malformed") from exc
        if any(token in ct_text for token in ("macroenabled", "vbaproject", "activex", "oleobject", "binary.macro")):
            raise UploadValidationError(
                "unsafe_document",
                "macro-enabled, activeX or embedded-content Office files are not allowed",
                status_code=415,
            )
        expected_type = (
            "spreadsheetml.sheet.main+xml" if fmt == "xlsx"
            else "wordprocessingml.document.main+xml"
        )
        if expected_type not in ct_text:
            raise _ooxml_zip_error(f"file is not a valid macro-free .{fmt} package")


def _check_common_magic(data: bytes, fmt: str, extension: str) -> None:
    if data.startswith(_EXECUTABLE_MAGICS) or data.startswith(b"#!"):
        raise UploadValidationError("executable_not_allowed", "executable or script content is not allowed", status_code=415)
    if data.startswith(_OLE_MAGIC):
        raise UploadValidationError(
            "unsafe_document_type",
            "legacy or macro-enabled OLE Office files are not allowed; upload macro-free .xlsx or .docx",
            status_code=415,
        )
    if data.startswith(_ARCHIVE_MAGICS):
        raise UploadValidationError("archive_not_allowed", "compressed archive content is not allowed", status_code=415)
    if len(data) > 262 and data[257:262] == b"ustar":
        raise UploadValidationError("archive_not_allowed", "archive content is not allowed", status_code=415)
    if data.startswith(_ZIP_MAGICS):
        if fmt not in ("xlsx", "docx"):
            raise UploadValidationError("archive_not_allowed", "archive content is not allowed", status_code=415)
        return
    if fmt == "xlsx" or fmt == "docx":
        raise UploadValidationError("invalid_document", f"file is not a valid macro-free .{extension.lstrip('.')} package")


def validate_upload(
    filename: Any,
    data: Any,
    *,
    content_type: Any = None,
    max_bytes: int = MAX_UPLOAD_BYTES,
) -> ValidatedUpload:
    """Safely validate an upload before extraction.

    Raises ``UploadValidationError`` with a stable ``code`` and plain message
    for rejected files.  Never trusts filename/MIME alone and never returns raw
    file bytes.
    """
    safe_filename, extension, fmt = _validate_filename(filename)
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise UploadValidationError("invalid_content", "file content must be bytes")
    content = bytes(data)
    if not content:
        raise UploadValidationError("empty_file", "file is empty")
    if not isinstance(max_bytes, int) or max_bytes < 1 or max_bytes > MAX_UPLOAD_BYTES:
        raise UploadValidationError("invalid_limits", "upload size limit is invalid")
    if len(content) > max_bytes:
        raise UploadValidationError(
            "file_too_large",
            f"file is larger than the {max_bytes}-byte upload limit",
            status_code=413,
        )
    declared = _normalise_content_type(content_type)
    if declared is not None and declared not in MEDIA_TYPES[fmt]:
        raise UploadValidationError(
            "content_type_mismatch",
            "declared content type does not match the file extension",
            status_code=415,
        )
    if content.startswith(_EXECUTABLE_MAGICS) or content.startswith(b"#!"):
        raise UploadValidationError("executable_not_allowed", "executable or script content is not allowed", status_code=415)
    if content.startswith(_OLE_MAGIC):
        raise UploadValidationError(
            "unsafe_document_type",
            "legacy or macro-enabled OLE Office files are not allowed; upload macro-free .xlsx or .docx",
            status_code=415,
        )
    if fmt in ("xlsx", "docx"):
        if not content.startswith(_ZIP_MAGICS):
            _check_common_magic(content, fmt, extension)
            raise UploadValidationError("invalid_document", f"file is not a valid macro-free .{fmt} package")
        _validate_ooxml_package(content, fmt)
    elif content.startswith(_ZIP_MAGICS):
        raise UploadValidationError("archive_not_allowed", "archive content is not allowed", status_code=415)
    elif content.startswith(_ARCHIVE_MAGICS) or (len(content) > 262 and content[257:262] == b"ustar"):
        raise UploadValidationError("archive_not_allowed", "archive content is not allowed", status_code=415)
    elif fmt == "pdf":
        if not content.lstrip()[:5] == b"%PDF-":
            raise UploadValidationError("invalid_document", "file is not a valid PDF document")
        if _PDF_ACTIVE_RE.search(content):
            raise UploadValidationError(
                "unsafe_document",
                "PDF files containing active or embedded content are not allowed",
                status_code=415,
            )
    elif fmt == "csv":
        if content.lstrip()[:5] == b"%PDF-":
            raise UploadValidationError("invalid_document", "file content does not match the .csv extension")
        if any(byte in content for byte in _CONTROL_BYTES) or b"\x00" in content:
            raise UploadValidationError("invalid_document", "CSV contains binary or control characters")
        try:
            content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise UploadValidationError("invalid_encoding", "CSV must be UTF-8 text") from exc
    else:  # defensive; ALLOWED_FORMATS only contains the four formats above
        raise UploadValidationError("unsupported_file_type", "unsupported upload type", status_code=415)

    return ValidatedUpload(
        filename=safe_filename,
        safe_filename=safe_filename,
        extension=extension,
        format=fmt,
        media_type=DEFAULT_MEDIA_TYPES[fmt],
        declared_content_type=declared,
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        extraction_supported=fmt in EXTRACTION_SUPPORTED_FORMATS,
        content=content,
    )


# ---------------------------------------------------------------------------
# Native text/table extraction (stdlib only)
# ---------------------------------------------------------------------------

def _local(tag: Any) -> str:
    return str(tag).rsplit("}", 1)[-1]


def _child(elem: ET.Element, name: str) -> ET.Element | None:
    for child in list(elem):
        if _local(child.tag) == name:
            return child
    return None


def _children(elem: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in list(elem) if _local(child.tag) == name]


def _descendants(elem: ET.Element, name: str) -> list[ET.Element]:
    return [node for node in elem.iter() if _local(node.tag) == name]


def _parse_xml(data: bytes, *, label: str) -> ET.Element:
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise DocumentExtractionError("invalid_document", f"{label} XML is malformed") from exc


def _check_table_limits(headers: list[str], rows: list[list[str]], *, total_rows: int) -> None:
    if len(headers) > MAX_COLUMNS:
        raise DocumentExtractionError(
            "upload_limits_exceeded",
            f"table has more than {MAX_COLUMNS} columns; split the upload",
            status_code=413,
        )
    if len(rows) > MAX_ROWS or total_rows > MAX_ROWS:
        raise DocumentExtractionError(
            "upload_limits_exceeded",
            f"document has more than {MAX_ROWS} data rows; split the upload",
            status_code=413,
        )
    for row in rows:
        if len(row) > MAX_COLUMNS:
            raise DocumentExtractionError(
                "upload_limits_exceeded",
                f"table row has more than {MAX_COLUMNS} columns; split the upload",
                status_code=413,
            )
        for value in row:
            if len(value) > MAX_CELL_CHARS:
                raise DocumentExtractionError("upload_limits_exceeded", "table cell exceeds the safe text limit", status_code=413)
    for value in headers:
        if len(value) > MAX_CELL_CHARS:
            raise DocumentExtractionError("upload_limits_exceeded", "table header exceeds the safe text limit", status_code=413)


def _extract_csv(content: bytes, warnings: list[str]) -> list[ExtractedTable]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DocumentExtractionError("invalid_encoding", "CSV must be UTF-8 text") from exc
    if "\ufeff" in text:
        text = text.replace("\ufeff", "")
    sample = text[:4096]
    delimiter = ","
    first_line = next((line for line in sample.splitlines() if line.strip()), "")
    counts = {candidate: first_line.count(candidate) for candidate in (",", ";", "\t", "|")}
    if counts[","] == 0 and any(value > 0 for value in counts.values()):
        delimiter = max(counts, key=counts.get)
    else:
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
            if dialect.delimiter in ",;\t|":
                delimiter = dialect.delimiter
        except csv.Error:
            delimiter = ","
    parsed: list[list[str]] = []
    try:
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
        for row in reader:
            if not row or all(cell == "" for cell in row):
                continue
            parsed.append(row)
            if len(parsed) > MAX_ROWS + 1:
                raise DocumentExtractionError(
                    "upload_limits_exceeded",
                    f"document has more than {MAX_ROWS} data rows; split the upload",
                    status_code=413,
                )
    except csv.Error as exc:
        raise DocumentExtractionError("invalid_document", "CSV is malformed") from exc
    if not parsed:
        raise DocumentExtractionError("empty_document", "CSV contains no header row")
    headers = list(parsed[0])
    if not any(header != "" for header in headers):
        raise DocumentExtractionError("invalid_document", "CSV header row is empty")
    if len(headers) > MAX_COLUMNS:
        raise DocumentExtractionError(
            "upload_limits_exceeded",
            f"table has more than {MAX_COLUMNS} columns; split the upload",
            status_code=413,
        )
    rows: list[list[str]] = []
    for index, raw_row in enumerate(parsed[1:], start=2):
        if len(raw_row) != len(headers):
            raise DocumentExtractionError(
                "invalid_document",
                f"CSV row {index} has {len(raw_row)} columns; expected {len(headers)}",
            )
        rows.append([str(cell) for cell in raw_row])
    _check_table_limits(headers, rows, total_rows=len(rows))
    if not rows:
        warnings.append("CSV has a header row but no data rows")
    return [ExtractedTable(name="CSV", headers=headers, rows=rows)]


def _col_index(letters: str) -> int:
    value = 0
    for char in letters.upper():
        if "A" <= char <= "Z":
            value = value * 26 + (ord(char) - ord("A") + 1)
        else:
            raise DocumentExtractionError("invalid_document", "worksheet cell reference is invalid")
    return max(0, value - 1)


def _xml_text(elem: ET.Element | None, *, skip_names: frozenset[str] = frozenset()) -> str:
    if elem is None:
        return ""
    parts: list[str] = []

    def walk(node: ET.Element) -> None:
        name = _local(node.tag)
        if name in skip_names:
            return
        if name == "t":
            if node.text:
                parts.append(node.text)
            return
        if name == "tab":
            parts.append("\t")
            return
        if name in ("br", "cr"):
            parts.append("\n")
            return
        for child in list(node):
            walk(child)

    walk(elem)
    return "".join(parts)


def _extract_xlsx(content: bytes, warnings: list[str], *, filename: str) -> list[ExtractedTable]:
    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except (zipfile.BadZipFile, OSError) as exc:
        raise DocumentExtractionError("invalid_document", "XLSX package is unreadable") from exc
    with zf:
        try:
            names = set(zf.namelist())
            workbook = _parse_xml(zf.read("xl/workbook.xml"), label="workbook")
            shared: list[str] = []
            if "xl/sharedStrings.xml" in names:
                shared_root = _parse_xml(zf.read("xl/sharedStrings.xml"), label="shared-strings")
                for item in _descendants(shared_root, "si"):
                    shared.append(_xml_text(item, skip_names=frozenset({"rPh", "phoneticPr"})))
            rels: dict[str, str] = {}
            if "xl/_rels/workbook.xml.rels" in names:
                rels_root = _parse_xml(zf.read("xl/_rels/workbook.xml.rels"), label="workbook-relationships")
                for rel in _descendants(rels_root, "Relationship"):
                    rel_id = rel.attrib.get("Id")
                    target = rel.attrib.get("Target")
                    if rel_id and target:
                        rels[rel_id] = target
            sheet_nodes = _descendants(workbook, "sheet")
            if not sheet_nodes:
                raise DocumentExtractionError("invalid_document", "workbook contains no worksheets")
            if len(sheet_nodes) > MAX_TABLES:
                raise DocumentExtractionError(
                    "upload_limits_exceeded",
                    f"workbook has more than {MAX_TABLES} worksheets; split the upload",
                    status_code=413,
                )
            tables: list[ExtractedTable] = []
            total_rows = 0
            for sheet_number, sheet_node in enumerate(sheet_nodes, start=1):
                sheet_name = sheet_node.attrib.get("name") or f"Sheet {sheet_number}"
                rel_id = None
                for key, value in sheet_node.attrib.items():
                    if _local(key) == "id":
                        rel_id = value
                        break
                if not rel_id or rel_id not in rels:
                    raise DocumentExtractionError("invalid_document", "worksheet relationship is missing")
                target = rels[rel_id]
                if target.startswith("/"):
                    sheet_path = target.lstrip("/")
                else:
                    sheet_path = posixpath.normpath(posixpath.join("xl", target))
                if sheet_path.startswith("../") or sheet_path == ".." or sheet_path not in names:
                    raise DocumentExtractionError("invalid_document", "worksheet part is missing or unsafe")
                sheet_root = _parse_xml(zf.read(sheet_path), label="worksheet")
                sheet_data = _child(sheet_root, "sheetData")
                if sheet_data is None:
                    warnings.append(f"worksheet {sheet_name!r} has no cell data")
                    continue
                row_map: dict[int, dict[int, str]] = {}
                max_col = -1
                fallback_row = 0
                for row_el in _children(sheet_data, "row"):
                    row_attr = row_el.attrib.get("r")
                    try:
                        row_number = int(row_attr) if row_attr else fallback_row + 1
                    except ValueError:
                        row_number = fallback_row + 1
                    fallback_row = max(fallback_row, row_number)
                    cells = _children(row_el, "c")
                    fallback_col = 0
                    for cell in cells:
                        ref = cell.attrib.get("r", "")
                        match = re.fullmatch(r"([A-Za-z]+)(\d+)", ref)
                        if match:
                            col = _col_index(match.group(1))
                            row_num = int(match.group(2))
                        else:
                            col = fallback_col
                            row_num = row_number
                        fallback_col = col + 1
                        max_col = max(max_col, col)
                        cell_type = cell.attrib.get("t") or ""
                        v_el = _child(cell, "v")
                        raw_value = v_el.text if v_el is not None and v_el.text is not None else None
                        if cell_type == "inlineStr":
                            inline = _child(cell, "is")
                            value = _xml_text(inline, skip_names=frozenset({"rPh", "phoneticPr"}))
                        elif cell_type == "s":
                            if raw_value is None or raw_value.strip() == "":
                                value = ""
                            else:
                                try:
                                    index = int(raw_value.strip())
                                    value = shared[index]
                                except (ValueError, IndexError) as exc:
                                    raise DocumentExtractionError(
                                        "invalid_document",
                                        "worksheet references an invalid shared string",
                                    ) from exc
                        elif raw_value is None:
                            if _child(cell, "f") is not None:
                                warnings.append(
                                    f"worksheet {sheet_name!r} cell {ref or '?'} has a formula without a cached value; left blank"
                                )
                            value = ""
                        else:
                            value = str(raw_value)
                        row_map.setdefault(row_num, {})[col] = value
                non_empty_rows = [
                    (number, cells) for number, cells in sorted(row_map.items())
                    if any(value != "" for value in cells.values())
                ]
                if not non_empty_rows:
                    warnings.append(f"worksheet {sheet_name!r} has no non-empty cells")
                    continue
                header_number, header_cells = non_empty_rows[0]
                data_pairs = non_empty_rows[1:]
                width = max_col + 1
                if width <= 0:
                    continue
                headers = [header_cells.get(col, "") for col in range(width)]
                rows = [[cells.get(col, "") for col in range(width)] for _number, cells in data_pairs]
                _check_table_limits(headers, rows, total_rows=total_rows + len(rows))
                total_rows += len(rows)
                if not rows:
                    warnings.append(f"worksheet {sheet_name!r} has a header row but no data rows")
                tables.append(ExtractedTable(name=str(sheet_name), headers=headers, rows=rows))
            if not tables:
                raise DocumentExtractionError("empty_document", "workbook contains no non-empty cells")
            return tables
        except (KeyError, zipfile.BadZipFile, RuntimeError, OSError, EOFError, zlib.error) as exc:
            raise DocumentExtractionError("invalid_document", "XLSX package is missing required parts") from exc


def _docx_paragraph_text(paragraph: ET.Element) -> str:
    parts: list[str] = []

    def walk(node: ET.Element) -> None:
        for child in list(node):
            name = _local(child.tag)
            if name == "t":
                if child.text:
                    parts.append(child.text)
            elif name == "tab":
                parts.append("\t")
            elif name in ("br", "cr"):
                parts.append("\n")
            elif name in ("pPr", "rPr", "sectPr", "del", "moveFrom", "instrText", "delText"):
                continue
            else:
                walk(child)

    walk(paragraph)
    return "".join(parts)


def _docx_cell_text(cell: ET.Element) -> str:
    paragraph_texts: list[str] = []
    for child in list(cell):
        name = _local(child.tag)
        if name == "p":
            paragraph_texts.append(_docx_paragraph_text(child))
        elif name == "tbl":
            # Nested tables are not flattened into parent cells; leave parent cell text as its paragraphs.
            continue
    return "\n".join(paragraph_texts)


def _extract_docx(content: bytes, warnings: list[str], *, filename: str) -> tuple[list[ExtractedTable], list[str]]:
    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except (zipfile.BadZipFile, OSError) as exc:
        raise DocumentExtractionError("invalid_document", "DOCX package is unreadable") from exc
    with zf:
        try:
            root = _parse_xml(zf.read("word/document.xml"), label="document")
        except (KeyError, zipfile.BadZipFile, RuntimeError, OSError, EOFError, zlib.error) as exc:
            raise DocumentExtractionError("invalid_document", "DOCX package is missing its main document part") from exc
    body = _child(root, "body")
    if body is None:
        raise DocumentExtractionError("invalid_document", "DOCX document body is missing")
    text_blocks: list[str] = []
    tables: list[ExtractedTable] = []
    total_rows = 0
    for child in list(body):
        name = _local(child.tag)
        if name == "p":
            text = _docx_paragraph_text(child)
            if text != "":
                text_blocks.append(text)
        elif name == "tbl":
            raw_rows: list[list[str]] = []
            for tr in _children(child, "tr"):
                cells = [_docx_cell_text(tc) for tc in _children(tr, "tc")]
                if not cells or all(cell == "" for cell in cells):
                    continue
                raw_rows.append(cells)
            if not raw_rows:
                continue
            width = max(len(row) for row in raw_rows)
            headers = list(raw_rows[0]) + [""] * (width - len(raw_rows[0]))
            rows = [list(row) + [""] * (width - len(row)) for row in raw_rows[1:]]
            _check_table_limits(headers, rows, total_rows=total_rows + len(rows))
            total_rows += len(rows)
            table_name = f"Table {len(tables) + 1}"
            if not rows:
                warnings.append(f"{table_name} has a header row but no data rows")
            tables.append(ExtractedTable(name=table_name, headers=headers, rows=rows))
            if len(tables) > MAX_TABLES:
                raise DocumentExtractionError(
                    "upload_limits_exceeded",
                    f"document has more than {MAX_TABLES} tables; split the upload",
                    status_code=413,
                )
    return tables, text_blocks


def extract_document(
    upload_or_filename: ValidatedUpload | Any,
    content: Any = None,
    *,
    content_type: Any = None,
) -> ExtractionResult:
    """Extract text/tables using only stdlib parsers (no package installs).

    Accepts either an already-validated ``ValidatedUpload`` or a filename plus
    bytes.  PDF is recognized by validation but raises ``UnsupportedDocumentError``
    (code ``unsupported_document_type``) with a clear message because no PDF
    parser dependency is declared in this project environment.
    """
    if isinstance(upload_or_filename, ValidatedUpload):
        if content is not None:
            raise DocumentExtractionError("invalid_request", "content must not be supplied with ValidatedUpload")
        validated = upload_or_filename
    else:
        validated = validate_upload(upload_or_filename, content, content_type=content_type)
    if validated.format not in EXTRACTION_SUPPORTED_FORMATS:
        if validated.format == "pdf":
            raise UnsupportedDocumentError(
                "unsupported_document_type",
                "Unsupported document type for extraction: PDF text/table extraction is unavailable because no "
                "declared PDF parser dependency is present in this environment; no packages were installed. "
                "Supported extraction types are CSV, XLSX and DOCX.",
                status_code=415,
            )
        raise UnsupportedDocumentError(
            "unsupported_document_type",
            "Unsupported document type for extraction; supported extraction types are CSV, XLSX and DOCX.",
            status_code=415,
        )
    if not validated.content:
        if isinstance(upload_or_filename, ValidatedUpload):
            raise DocumentExtractionError("invalid_request", "validated upload content is unavailable; validate bytes first")
        raise DocumentExtractionError("invalid_request", "file content is required")
    warnings: list[str] = []
    text_blocks: list[str] = []
    if validated.format == "csv":
        tables = _extract_csv(validated.content, warnings)
    elif validated.format == "xlsx":
        tables = _extract_xlsx(validated.content, warnings, filename=validated.safe_filename)
    elif validated.format == "docx":
        tables, text_blocks = _extract_docx(validated.content, warnings, filename=validated.safe_filename)
    else:  # pragma: no cover - guarded above
        raise UnsupportedDocumentError("unsupported_document_type", "unsupported document type for extraction", status_code=415)
    return ExtractionResult(
        format=validated.format,
        media_type=validated.media_type,
        filename=validated.safe_filename,
        tables=tables,
        text_blocks=text_blocks,
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# Column-mapping classifier (proposals only; never invents/alters values)
# ---------------------------------------------------------------------------

AUTO_MAP_CONFIDENCE = 0.85
MIN_CANDIDATE_CONFIDENCE = 0.50
AMBIGUITY_MARGIN = 0.03

_NOISE_HEADER_TOKENS = frozenset({"utc", "awst", "gmt", "aest", "aedt", "acst"})

# field -> (group, destination, aliases)
_CANONICAL_FIELDS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    # Site fields (runway side)
    "site_id": ("site", "runway", (
        "site_id", "site id", "site_code", "site code", "site_ref", "site reference",
        "siteid", "id", "identifier",
    )),
    "site_name": ("site", "runway", (
        "site_name", "site name", "mine_name", "mine name", "location_name",
        "location name", "site_label", "site label", "name",
    )),
    "site_address": ("site", "runway", (
        "site_address", "site address", "address", "location_address", "location address",
    )),
    "site_region": ("site", "runway", (
        "site_region", "site region", "region", "state", "territory",
    )),
    "site_latitude": ("site", "runway", (
        "site_latitude", "site latitude", "latitude", "lat",
    )),
    "site_longitude": ("site", "runway", (
        "site_longitude", "site longitude", "longitude", "lon", "lng", "long",
    )),
    # Tank / runway fields
    "measured_at": ("tank", "runway", (
        "measured_at", "measured at", "measured", "timestamp", "reading_time",
        "reading time", "reading_at", "reading at", "sample_at", "sample at",
        "observed_at", "observed at", "recorded_at", "recorded at", "date", "time",
    )),
    "tank_id": ("tank", "runway", (
        "tank_id", "tank id", "tank_code", "tank code", "tank_name", "tank name",
        "tank_number", "tank number", "tank", "id", "identifier",
    )),
    "tank_capacity_l": ("tank", "runway", (
        "tank_capacity_l", "tank capacity l", "tank_capacity", "tank capacity",
        "capacity_l", "capacity l", "capacity_litres", "capacity litres",
        "tank_capacity_litres", "tank capacity litres",
    )),
    "fuel_level_l": ("tank", "runway", (
        "fuel_level_l", "fuel level l", "fuel_level", "fuel level", "level_l",
        "level l", "fuel_level_litres", "fuel level litres", "stock_l", "stock l",
        "current_fuel_l", "current fuel l", "fuel_volume_l", "fuel volume l",
    )),
    "burn_lph": ("tank", "runway", (
        "burn_lph", "burn lph", "burn", "burn_rate", "burn rate", "burn_rate_lph",
        "burn rate lph", "consumption_lph", "consumption lph", "consumption_rate_lph",
        "consumption rate lph",
    )),
    "reserve_l": ("tank", "runway", (
        "reserve_l", "reserve l", "reserve", "reserve_litres", "reserve litres",
        "minimum_reserve_l", "minimum reserve l",
    )),
    "next_delivery_at": ("tank", "runway", (
        "next_delivery_at", "next delivery at", "next delivery", "delivery_at",
        "delivery at", "delivery_date", "delivery date", "delivery_time",
        "delivery time", "next_delivery_time", "next delivery time",
    )),
    "next_delivery_l": ("tank", "runway", (
        "next_delivery_l", "next delivery l", "delivery_l", "delivery l",
        "delivery_quantity_l", "delivery quantity l", "delivery_litres",
        "delivery litres", "next_delivery_litres", "next delivery litres",
    )),
    "delivery_confirmed": ("tank", "runway", (
        "delivery_confirmed", "delivery confirmed", "confirmed", "is_confirmed",
        "is confirmed", "delivery_status", "delivery status",
    )),
    # Fleet fields
    "fleet_id": ("fleet", "fleet", (
        "fleet_id", "fleet id", "fleet_code", "fleet code", "fleet_ref",
        "fleet reference", "id", "identifier",
    )),
    "fleet_name": ("fleet", "fleet", (
        "fleet_name", "fleet name", "name",
    )),
    "vehicle_id": ("fleet", "fleet", (
        "vehicle_id", "vehicle id", "vehicle_code", "vehicle code", "vehicle",
        "vehicle_rego", "vehicle rego", "rego", "registration", "truck_id",
        "truck id", "asset_id", "asset id",
    )),
    "vehicle_type": ("fleet", "fleet", (
        "vehicle_type", "vehicle type", "truck_type", "truck type",
        "equipment_type", "equipment type",
    )),
    "fleet_status": ("fleet", "fleet", (
        "fleet_status", "fleet status", "vehicle_status", "vehicle status", "status",
    )),
    "fleet_fuel_type": ("fleet", "fleet", (
        "fuel_type", "fuel type", "fleet_fuel_type", "fleet fuel type",
        "energy_type", "energy type",
    )),
    "fleet_latitude": ("fleet", "fleet", (
        "fleet_latitude", "fleet latitude", "latitude", "lat",
    )),
    "fleet_longitude": ("fleet", "fleet", (
        "fleet_longitude", "fleet longitude", "longitude", "lon", "lng", "long",
    )),
    "odometer_km": ("fleet", "fleet", (
        "odometer_km", "odometer km", "odometer", "distance_km", "distance km",
        "mileage_km", "mileage km",
    )),
    "last_seen_at": ("fleet", "fleet", (
        "last_seen_at", "last seen at", "last_seen", "last seen", "seen_at",
        "seen at", "last_seen_time", "last seen time", "date", "time",
    )),
    # Corridor fields
    "corridor_id": ("corridor", "corridor", (
        "corridor_id", "corridor id", "corridor_code", "corridor code",
        "corridor_ref", "corridor reference", "id", "identifier",
    )),
    "corridor_name": ("corridor", "corridor", (
        "corridor_name", "corridor name", "corridor", "route_name", "route name",
        "road_name", "road name", "name",
    )),
    "segment_id": ("corridor", "corridor", (
        "segment_id", "segment id", "segment", "segment_code", "segment code",
        "section_id", "section id", "road_segment", "road segment", "id", "identifier",
    )),
    "road_status": ("corridor", "corridor", (
        "road_status", "road status", "route_status", "route status", "status",
    )),
    "closure_status": ("corridor", "corridor", (
        "closure_status", "closure status", "closure", "closed", "is_closed",
        "is closed", "status",
    )),
    "risk_level": ("corridor", "corridor", (
        "risk_level", "risk level", "risk_rating", "risk rating", "risk_band",
        "risk band", "risk",
    )),
    "corridor_latitude": ("corridor", "corridor", (
        "corridor_latitude", "corridor latitude", "latitude", "lat",
    )),
    "corridor_longitude": ("corridor", "corridor", (
        "corridor_longitude", "corridor longitude", "longitude", "lon", "lng", "long",
    )),
    "effective_at": ("corridor", "corridor", (
        "effective_at", "effective at", "effective", "valid_from", "valid from",
        "effective_date", "effective date", "date", "time",
    )),
}

REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "runway": ("site_id", "measured_at", "tank_capacity_l", "fuel_level_l", "burn_lph", "reserve_l"),
    "fleet": ("fleet_id", "vehicle_id", "vehicle_type", "fleet_status"),
    "corridor": ("corridor_id", "corridor_name", "road_status"),
}


def _norm_header(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("column headers must be strings")
    text = unicodedata.normalize("NFKC", value).replace("\ufeff", "").lower()
    tokens = [token for token in re.split(r"[^a-z0-9]+", text) if token]
    tokens = [token for token in tokens if token not in _NOISE_HEADER_TOKENS]
    return " ".join(tokens)


_NORMALISED_FIELD_KEYS: dict[str, set[str]] = {}
for _field_name, (_group, _destination, _aliases) in _CANONICAL_FIELDS.items():
    _keys = {_norm_header(_field_name)}
    for _alias in _aliases:
        _keys.add(_norm_header(_alias))
    _keys.discard("")
    _NORMALISED_FIELD_KEYS[_field_name] = _keys


def _score_field(header_norm: str, field_name: str) -> float:
    keys = _NORMALISED_FIELD_KEYS[field_name]
    if not header_norm:
        return 0.0
    if header_norm in keys:
        return 0.98
    header_tokens = set(header_norm.split())
    if not header_tokens:
        return 0.0
    best = 0.0
    for key in keys:
        key_tokens = set(key.split())
        if not key_tokens:
            continue
        common = header_tokens & key_tokens
        if not common:
            continue
        jaccard = len(common) / len(header_tokens | key_tokens)
        containment = len(common) / min(len(header_tokens), len(key_tokens))
        score = 0.55 * jaccard + 0.25 * containment
        if score > best:
            best = score
    return min(best, 0.84)


def propose_column_mappings(headers: Any) -> dict[str, Any]:
    """Propose canonical site/tank/fleet/corridor column mappings.

    Returns mapping proposals with confidence and explicit human-review flags.
    It never returns filled/defaulted cell values and never writes to any store:
    ambiguous/conflicting columns, low-confidence fuzzy matches, unmapped
    columns and missing required destination fields all set
    ``requires_human_review=True``.  An ambiguous column never picks a target.
    """
    if not isinstance(headers, (list, tuple)):
        raise ValueError("headers must be a list or tuple of column names")
    original_headers = list(headers)
    if any(not isinstance(header, str) for header in original_headers):
        raise ValueError("column headers must be strings")
    if len(original_headers) > MAX_COLUMNS:
        raise ValueError(f"at most {MAX_COLUMNS} columns can be classified at once")
    mappings: list[dict[str, Any]] = []
    for index, header in enumerate(original_headers):
        header_norm = _norm_header(header)
        scored = []
        for field_name, (group, destination, _aliases) in _CANONICAL_FIELDS.items():
            score = _score_field(header_norm, field_name)
            if score >= MIN_CANDIDATE_CONFIDENCE:
                scored.append((score, field_name, group, destination))
        scored.sort(key=lambda item: (-item[0], item[1]))
        candidates = [
            {
                "target_field": field_name,
                "target_group": group,
                "destination": destination,
                "confidence": round(score, 2),
            }
            for score, field_name, group, destination in scored
        ]
        if not scored:
            mappings.append({
                "column_index": index,
                "source_column": header,
                "target_group": None,
                "destination": None,
                "target_field": None,
                "confidence": 0.0,
                "status": "unmapped" if header_norm else "unmapped",
                "requires_human_review": True,
                "candidates": [],
                "reason": "empty column name" if not header_norm else "no canonical field matched",
            })
            continue
        top_score = scored[0][0]
        top = [item for item in scored if top_score - item[0] <= AMBIGUITY_MARGIN]
        if len(top) > 1:
            mappings.append({
                "column_index": index,
                "source_column": header,
                "target_group": None,
                "destination": None,
                "target_field": None,
                "confidence": round(top_score, 2),
                "status": "ambiguous",
                "requires_human_review": True,
                "candidates": candidates,
                "reason": "multiple canonical fields match equally or nearly equally",
            })
            continue
        score, field_name, group, destination = scored[0]
        if score >= AUTO_MAP_CONFIDENCE:
            mappings.append({
                "column_index": index,
                "source_column": header,
                "target_group": group,
                "destination": destination,
                "target_field": field_name,
                "confidence": round(score, 2),
                "status": "proposed",
                "requires_human_review": False,
                "candidates": candidates,
                "reason": "header matches a canonical field or alias",
            })
        else:
            mappings.append({
                "column_index": index,
                "source_column": header,
                "target_group": group,
                "destination": destination,
                "target_field": field_name,
                "confidence": round(score, 2),
                "status": "low_confidence",
                "requires_human_review": True,
                "candidates": candidates,
                "reason": "fuzzy header match is below the auto-proposal confidence threshold",
            })
    # Duplicate/conflicting source columns proposing the same target must never
    # silently overwrite one another: flag every participant for human review.
    by_target: dict[str, list[dict[str, Any]]] = {}
    for mapping in mappings:
        if mapping["status"] in ("proposed", "low_confidence") and mapping["target_field"]:
            by_target.setdefault(mapping["target_field"], []).append(mapping)
    for target_field, group_mappings in by_target.items():
        if len(group_mappings) > 1:
            for mapping in group_mappings:
                mapping["status"] = "ambiguous"
                mapping["requires_human_review"] = True
                mapping["target_group"] = None
                mapping["destination"] = None
                mapping["target_field"] = None
                mapping["reason"] = f"multiple columns propose the same target field ({target_field})"
    unmapped_columns = [m["source_column"] for m in mappings if m["status"] == "unmapped"]
    ambiguous_columns = [m["source_column"] for m in mappings if m["status"] == "ambiguous"]
    low_confidence_columns = [m["source_column"] for m in mappings if m["status"] == "low_confidence"]
    destinations = {m["destination"] for m in mappings if m["status"] in ("proposed", "low_confidence") and m["destination"]}
    destination: str | None
    destination_conflict = False
    if len(destinations) == 1:
        destination = next(iter(destinations))
        confident_rows = [
            m for m in mappings
            if m["status"] in ("proposed", "low_confidence") and m["destination"] == destination
        ]
        destination_confidence = round(
            sum(m["confidence"] for m in confident_rows) / len(confident_rows), 2
        ) if confident_rows else 0.0
    elif len(destinations) > 1:
        destination = None
        destination_confidence = 0.0
        destination_conflict = True
    else:
        destination = None
        destination_confidence = 0.0
    missing_required_fields = [
        field_name for field_name in REQUIRED_FIELDS.get(destination, ())
        if not any(
            m["target_field"] == field_name and m["status"] in ("proposed", "low_confidence")
            for m in mappings
        )
    ] if destination else []
    review_reasons: list[str] = []
    if unmapped_columns:
        review_reasons.append("unmapped columns require human review: " + ", ".join(unmapped_columns))
    if ambiguous_columns:
        review_reasons.append("ambiguous/conflicting columns require human review: " + ", ".join(ambiguous_columns))
    if low_confidence_columns:
        review_reasons.append("low-confidence columns require human review: " + ", ".join(low_confidence_columns))
    if destination_conflict:
        review_reasons.append("columns propose multiple destinations: " + ", ".join(sorted(destinations)))
    if missing_required_fields:
        review_reasons.append("missing required destination fields: " + ", ".join(missing_required_fields))
    if not mappings:
        review_reasons.append("no columns were supplied for mapping")
    requires_human_review = bool(
        unmapped_columns or ambiguous_columns or low_confidence_columns or destination_conflict
        or missing_required_fields or destination is None or not mappings
    )
    return {
        "source_columns": original_headers,
        "mappings": mappings,
        "mapped_columns": [m["source_column"] for m in mappings if m["status"] == "proposed"],
        "unmapped_columns": unmapped_columns,
        "ambiguous_columns": ambiguous_columns,
        "low_confidence_columns": low_confidence_columns,
        "destination": destination,
        "destination_confidence": destination_confidence,
        "destination_conflict": destination_conflict,
        "missing_required_fields": missing_required_fields,
        "requires_human_review": requires_human_review,
        "review_reasons": review_reasons,
        "applied": False,
        "values_modified": False,
        "note": "Mapping proposals only. No source values were modified, defaulted, invented or applied; human review is required before applying any mapping.",
    }


# Short alias for callers/tests using classifier terminology.
classify_columns = propose_column_mappings


# ---------------------------------------------------------------------------
# Tenant-scoped ingestion service (backend seam; no HTTP/UI changes)
# ---------------------------------------------------------------------------

def _require_tenant_id(tenant_id: Any) -> str:
    if not isinstance(tenant_id, str) or not tenant_id:
        raise TenantScopeError("invalid_tenant_scope", "authenticated tenant_id is required")
    if len(tenant_id) > 200 or tenant_id != tenant_id.strip() or any(
        ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in tenant_id
    ):
        raise TenantScopeError("invalid_tenant_scope", "tenant_id must be a clean non-empty identifier")
    return tenant_id


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class DocumentIngestionService:
    """Tenant-scoped in-memory registry for validated document ingestion.

    Callers MUST pass the authenticated session's ``tenant_id`` to every
    method.  Values inside an uploaded file (including a ``tenant_id`` column)
    are never used for scope; cross-tenant get/list/delete calls look only in
    the caller's own tenant bucket and foreign upload ids are indistinguishable
    from missing ids.  Raw upload bytes are not persisted; only safe metadata,
    extracted tables/text and mapping proposals are kept.
    """

    def __init__(self, *, max_uploads_per_tenant: int = MAX_UPLOADS_PER_TENANT):
        if not isinstance(max_uploads_per_tenant, int) or max_uploads_per_tenant < 1:
            raise ValueError("max_uploads_per_tenant must be a positive integer")
        self._max_uploads_per_tenant = max_uploads_per_tenant
        self._lock = threading.RLock()
        self._uploads: dict[str, dict[str, dict[str, Any]]] = {}

    def ingest(
        self,
        tenant_id: Any,
        filename: Any,
        content: Any,
        *,
        content_type: Any = None,
        actor: Any = None,
    ) -> dict[str, Any]:
        tenant = _require_tenant_id(tenant_id)
        if actor is not None:
            if not isinstance(actor, str) or not actor.strip() or len(actor) > 200 or any(
                ord(ch) < 32 or ord(ch) == 127 for ch in actor
            ):
                raise TenantScopeError("invalid_actor", "actor must be a clean non-empty identifier")
        with self._lock:
            if len(self._uploads.get(tenant, {})) >= self._max_uploads_per_tenant:
                return {
                    "ok": False,
                    "tenant_id": tenant,
                    "error": {
                        "code": "tenant_quota_exceeded",
                        "message": "tenant upload quota reached; no upload was stored",
                        "status": 429,
                    },
                    "stored": False,
                }
        try:
            validated = validate_upload(filename, content, content_type=content_type)
            extraction = extract_document(validated)
        except DocumentIngestionError as exc:
            return {"ok": False, "tenant_id": tenant, "error": exc.to_dict(), "stored": False}
        proposals: list[dict[str, Any]] = []
        for index, table in enumerate(extraction.tables):
            proposal = propose_column_mappings(table.headers)
            proposal["table_index"] = index
            proposal["table_name"] = table.name
            proposals.append(proposal)
        if not proposals:
            classification = {
                "proposals": [],
                "destination": None,
                "destination_confidence": 0.0,
                "destination_conflict": False,
                "missing_required_fields": [],
                "requires_human_review": True,
                "review_reasons": ["no table found for column mapping"],
                "applied": False,
                "values_modified": False,
                "note": "Extraction returned text only; no values were invented or applied.",
            }
        else:
            destinations = {p["destination"] for p in proposals if p["destination"]}
            destination_conflict = len(destinations) > 1
            destination = next(iter(destinations)) if len(destinations) == 1 else None
            if destination:
                destination_rows = [p for p in proposals if p["destination"] == destination]
                destination_confidence = round(
                    sum(p["destination_confidence"] for p in destination_rows) / len(destination_rows), 2
                )
            else:
                destination_confidence = 0.0
            review_reasons: list[str] = []
            if destination_conflict:
                review_reasons.append("tables propose different destinations: " + ", ".join(sorted(destinations)))
            if destination is None and not destination_conflict:
                review_reasons.append("no single destination could be proposed")
            for proposal in proposals:
                review_reasons.extend(proposal.get("review_reasons", []))
            requires_review = bool(
                destination_conflict or destination is None
                or any(p["requires_human_review"] for p in proposals)
            )
            classification = {
                "proposals": proposals,
                "destination": destination,
                "destination_confidence": destination_confidence,
                "destination_conflict": destination_conflict,
                "missing_required_fields": sorted({
                    field_name for p in proposals for field_name in p.get("missing_required_fields", [])
                }) if destination else [],
                "requires_human_review": requires_review,
                "review_reasons": review_reasons,
                "applied": False,
                "values_modified": False,
                "note": "Classification proposals only; no source values were modified, defaulted, invented or applied. Human review is required before any mapping is used.",
            }
        upload_id = "upl_" + secrets.token_hex(8)
        record = {
            "ok": True,
            "tenant_id": tenant,
            "upload_id": upload_id,
            "created_at": _utc_now(),
            "actor": actor,
            "file": validated.to_dict(),
            "extraction": extraction.to_dict(),
            "classification": classification,
            "requires_human_review": bool(classification["requires_human_review"]),
            "applied": False,
        }
        with self._lock:
            tenant_bucket = self._uploads.setdefault(tenant, {})
            if len(tenant_bucket) >= self._max_uploads_per_tenant:
                return {
                    "ok": False,
                    "tenant_id": tenant,
                    "error": {
                        "code": "tenant_quota_exceeded",
                        "message": "tenant upload quota reached; no upload was stored",
                        "status": 429,
                    },
                    "stored": False,
                }
            tenant_bucket[upload_id] = deepcopy(record)
        return deepcopy(record)

    def list_uploads(self, tenant_id: Any) -> list[dict[str, Any]]:
        tenant = _require_tenant_id(tenant_id)
        with self._lock:
            return [deepcopy(record) for record in self._uploads.get(tenant, {}).values()]

    def count_uploads(self, tenant_id: Any) -> int:
        tenant = _require_tenant_id(tenant_id)
        with self._lock:
            return len(self._uploads.get(tenant, {}))

    def get_upload(self, tenant_id: Any, upload_id: Any) -> dict[str, Any] | None:
        tenant = _require_tenant_id(tenant_id)
        if not isinstance(upload_id, str) or not upload_id:
            return None
        with self._lock:
            record = self._uploads.get(tenant, {}).get(upload_id)
            return deepcopy(record) if record is not None else None

    def delete_upload(self, tenant_id: Any, upload_id: Any) -> bool:
        tenant = _require_tenant_id(tenant_id)
        if not isinstance(upload_id, str) or not upload_id:
            return False
        with self._lock:
            tenant_bucket = self._uploads.get(tenant)
            if not tenant_bucket or upload_id not in tenant_bucket:
                return False
            del tenant_bucket[upload_id]
            if not tenant_bucket:
                self._uploads.pop(tenant, None)
            return True


__all__ = [
    "MAX_UPLOAD_BYTES",
    "MAX_FILENAME_LENGTH",
    "MAX_ROWS",
    "MAX_COLUMNS",
    "MAX_TABLES",
    "MAX_CELL_CHARS",
    "MAX_ZIP_MEMBERS",
    "MAX_ZIP_UNCOMPRESSED_BYTES",
    "MAX_UPLOADS_PER_TENANT",
    "ALLOWED_FORMATS",
    "EXTRACTION_SUPPORTED_FORMATS",
    "MEDIA_TYPES",
    "DEFAULT_MEDIA_TYPES",
    "AUTO_MAP_CONFIDENCE",
    "MIN_CANDIDATE_CONFIDENCE",
    "REQUIRED_FIELDS",
    "DocumentIngestionError",
    "UploadValidationError",
    "DocumentExtractionError",
    "UnsupportedDocumentError",
    "TenantScopeError",
    "ValidatedUpload",
    "ExtractedTable",
    "ExtractionResult",
    "validate_upload",
    "extract_document",
    "propose_column_mappings",
    "classify_columns",
    "DocumentIngestionService",
]

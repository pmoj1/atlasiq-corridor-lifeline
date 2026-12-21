"""Durable tenant-scoped persistence for pilot document ingestion (A295).

Backend module only.  A289's ``pilot_document_ingestion.DocumentIngestionService``
is an in-memory seam; this module wraps the same A289 validation/extraction/
column-mapping pipeline with a SQLite-backed store that survives process reopen
and follows the existing ``PilotStore`` / ``FeedbackStore`` private-SQLite
patterns:

* The caller supplies the ``path`` (use the existing private ``pilot.sqlite3``
  path like ``FeedbackStore`` so the existing backup/restore set includes the
  ``pilot_document_uploads`` table, or an isolated path in tests).
* Every operation requires a clean ``tenant_id`` from the authenticated session;
  values in uploaded files or payloads never select or change tenant scope.
  Queries filter by ``tenant_id`` and upload id, so foreign and missing upload
  ids return the same result on get/list/delete/review (no existence oracle).
* Persisted per-upload data is metadata, extraction summary metadata (table
  names/headers/row counts, warning strings, text block count), the A289
  column-mapping proposal, and human review state.  **Raw file bytes, extracted
  cell rows, paragraph text and secrets are never persisted**; only the SHA-256
  digest and safe file metadata are stored.
* Per-tenant upload-count and payload-byte quotas are enforced atomically in a
  ``BEGIN IMMEDIATE`` transaction together with the insert, matching
  ``PilotStore``/``FeedbackStore`` quota semantics; exceeding quota raises
  ``PilotDocumentQuotaExceeded`` and writes nothing.
* Corrupt/unreadable stores fail closed with a clear
  ``PilotDocumentStoreCorruptError``: unreadable SQLite files, failed
  ``PRAGMA integrity_check``, unexpected/incomplete tables, malformed payloads
  or mismatched row metadata all raise a clear error instead of silently
  recreating an empty store, skipping rows or returning partial data.

Backend-only: no HTTP/server/API/frontend/UI wiring was changed by A295.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import sqlite3
import threading
from typing import Any

from .pilot_document_ingestion import DocumentIngestionService, TenantScopeError
from .tenant_auth import prepare_private_sqlite

MAX_DOCUMENT_LIST_LIMIT = 500
MAX_DOCUMENT_LIST_OFFSET = 100_000
DEFAULT_MAX_DOCUMENTS_PER_TENANT = 100
DEFAULT_MAX_DOCUMENT_BYTES_PER_TENANT = 8 * 1024 * 1024
MAX_ACTOR_LENGTH = 200
MAX_REVIEW_NOTE = 2_000

REVIEW_STATUSES = (
    "pending_review",      # mapping has ambiguous/unmapped/conflicting/low-confidence flags
    "mapping_proposed",    # all required fields mapped cleanly; still a proposal until reviewed
    "reviewed",            # a human reviewer accepted/closed review of this upload
    "rejected",            # a human reviewer rejected this upload/mapping
)

_TABLE_NAME = "pilot_document_uploads"
_EXPECTED_COLUMNS = frozenset({
    "upload_id", "tenant_id", "created_at", "updated_at", "actor",
    "filename", "extension", "format", "media_type", "declared_content_type",
    "size_bytes", "sha256", "extraction_supported", "destination",
    "destination_confidence", "requires_human_review", "review_status",
    "reviewed_by", "reviewed_at", "review_note", "payload",
})
_SCHEMA_SQL = (
    "CREATE TABLE IF NOT EXISTS pilot_document_uploads ("
    " upload_id TEXT PRIMARY KEY,"
    " tenant_id TEXT NOT NULL,"
    " created_at TEXT NOT NULL,"
    " updated_at TEXT NOT NULL,"
    " actor TEXT,"
    " filename TEXT NOT NULL,"
    " extension TEXT NOT NULL,"
    " format TEXT NOT NULL,"
    " media_type TEXT NOT NULL,"
    " declared_content_type TEXT,"
    " size_bytes INTEGER NOT NULL,"
    " sha256 TEXT NOT NULL,"
    " extraction_supported INTEGER NOT NULL,"
    " destination TEXT,"
    " destination_confidence REAL NOT NULL,"
    " requires_human_review INTEGER NOT NULL,"
    " review_status TEXT NOT NULL,"
    " reviewed_by TEXT,"
    " reviewed_at TEXT,"
    " review_note TEXT,"
    " payload TEXT NOT NULL);"
    " CREATE INDEX IF NOT EXISTS idx_pilot_document_uploads_tenant"
    " ON pilot_document_uploads(tenant_id, created_at DESC);"
    " CREATE INDEX IF NOT EXISTS idx_pilot_document_uploads_tenant_review"
    " ON pilot_document_uploads(tenant_id, review_status);"
)


class PilotDocumentStoreError(Exception):
    """Base error for the durable pilot document store."""

    code = "pilot_document_store_error"


class PilotDocumentStoreCorruptError(PilotDocumentStoreError):
    """The store is corrupt/unreadable; operations fail closed clearly."""

    code = "pilot_document_store_corrupt"


class PilotDocumentQuotaExceeded(PilotDocumentStoreError):
    """A per-tenant document row/byte cap would be exceeded; nothing was written."""

    code = "pilot_document_quota_exceeded"


def _stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _require_tenant_id(tenant_id: Any) -> str:
    if not isinstance(tenant_id, str) or not tenant_id:
        raise TenantScopeError("invalid_tenant_scope", "authenticated tenant_id is required")
    if len(tenant_id) > 200 or tenant_id != tenant_id.strip() or any(
        ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in tenant_id
    ):
        raise TenantScopeError("invalid_tenant_scope", "tenant_id must be a clean non-empty identifier")
    return tenant_id


def _validate_actor(actor: Any) -> str | None:
    if actor is None:
        return None
    if not isinstance(actor, str) or not actor.strip() or len(actor) > MAX_ACTOR_LENGTH or any(
        ord(ch) < 32 or ord(ch) == 127 for ch in actor
    ):
        raise TenantScopeError("invalid_actor", "actor must be a clean non-empty identifier")
    return actor


def _validate_reviewer(reviewer: Any) -> str:
    if not isinstance(reviewer, str) or not reviewer.strip() or len(reviewer) > MAX_ACTOR_LENGTH:
        raise ValueError("reviewer must be a clean non-empty identifier")
    if reviewer != reviewer.strip() or any(ord(ch) < 32 or ord(ch) == 127 for ch in reviewer):
        raise ValueError("reviewer must be a clean non-empty identifier")
    return reviewer


def _validate_review_note(note: Any) -> str | None:
    if note is None:
        return None
    if not isinstance(note, str):
        raise ValueError("review note must be text or null")
    if len(note) > MAX_REVIEW_NOTE:
        raise ValueError(f"review note must be {MAX_REVIEW_NOTE} characters or fewer")
    for char in note:
        code = ord(char)
        if code == 127 or (code < 32 and char not in "\n\r\t"):
            raise ValueError("review note contains unsupported control characters")
    return note


def _initial_review_state(requires_human_review: bool) -> dict[str, Any]:
    return {
        "status": "pending_review" if requires_human_review else "mapping_proposed",
        "requires_human_review": bool(requires_human_review),
        "reviewed": False,
        "reviewed_by": None,
        "reviewed_at": None,
        "review_note": None,
    }


def _extraction_summary(extraction: dict[str, Any]) -> dict[str, Any]:
    """Persist table/text metadata only — never cell rows or paragraph text."""
    tables = []
    for table in extraction.get("tables", []):
        headers = table.get("headers", [])
        rows = table.get("rows", [])
        tables.append({
            "name": table.get("name", ""),
            "headers": [str(header) for header in headers],
            "row_count": int(table.get("row_count", len(rows))),
            "column_count": int(table.get("column_count", len(headers))),
        })
    return {
        "format": extraction.get("format", ""),
        "media_type": extraction.get("media_type", ""),
        "filename": extraction.get("filename", ""),
        "table_count": len(tables),
        "tables": tables,
        "text_block_count": len(extraction.get("text_blocks", [])),
        "warnings": [str(warning) for warning in extraction.get("warnings", [])],
    }


class PilotDocumentStore:
    """SQLite-backed tenant-scoped durable store for A289 upload records.

    ``path`` may be the existing private ``pilot.sqlite3`` file (so existing
    pilot backup/restore snapshots include ``pilot_document_uploads`` like
    ``pilot_feedback``) or an isolated file in tests.  ``:memory:`` is supported
    for isolated unit tests but does not survive close/reopen (by definition).
    """

    def __init__(
        self,
        path: Any,
        *,
        max_uploads_per_tenant: int = DEFAULT_MAX_DOCUMENTS_PER_TENANT,
        max_bytes_per_tenant: int = DEFAULT_MAX_DOCUMENT_BYTES_PER_TENANT,
    ):
        if not isinstance(max_uploads_per_tenant, int) or isinstance(max_uploads_per_tenant, bool) or max_uploads_per_tenant < 1:
            raise ValueError("max_uploads_per_tenant must be a positive integer")
        if not isinstance(max_bytes_per_tenant, int) or isinstance(max_bytes_per_tenant, bool) or max_bytes_per_tenant < 1:
            raise ValueError("max_bytes_per_tenant must be a positive integer")
        self.path = Path(path)
        self._memory = str(path) == ":memory:"
        if not self._memory:
            prepare_private_sqlite(self.path)
        self.max_uploads_per_tenant = max_uploads_per_tenant
        self.max_bytes_per_tenant = max_bytes_per_tenant
        self._lock = threading.RLock()
        self._closed = False
        self._db: sqlite3.Connection | None = None
        try:
            self._db = sqlite3.connect(
                ":memory:" if self._memory else str(self.path),
                timeout=5, check_same_thread=False)
            if not self._memory:
                os.chmod(self.path, 0o600)
            self._db.execute("PRAGMA busy_timeout=5000")
            self._db.row_factory = sqlite3.Row
            with self._lock:
                self._initialize_locked()
        except PilotDocumentStoreCorruptError:
            self._close_quietly()
            raise
        except (sqlite3.DatabaseError, OSError) as exc:
            self._close_quietly()
            raise PilotDocumentStoreCorruptError(
                "Pilot document store is corrupt or unreadable; refusing to open. "
                "No empty store was created; restore from backup or inspect the database before retrying."
            ) from exc

    def _close_quietly(self) -> None:
        if self._db is not None:
            try:
                self._db.close()
            except Exception:
                pass
            self._db = None

    def _initialize_locked(self) -> None:
        try:
            integrity = self._db.execute("PRAGMA integrity_check").fetchall()
            if [tuple(row) for row in integrity] != [("ok",)]:
                raise PilotDocumentStoreCorruptError(
                    "Pilot document store is corrupt or unreadable (integrity check failed); refusing to open."
                )
            tables = {
                row[0] for row in self._db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            }
            if _TABLE_NAME in tables:
                columns = {
                    row[1] for row in self._db.execute(
                        f"PRAGMA table_info({_TABLE_NAME})"
                    ).fetchall()
                }
                missing = _EXPECTED_COLUMNS - columns
                if missing:
                    raise PilotDocumentStoreCorruptError(
                        "Pilot document store schema is incomplete or corrupt; refusing to open."
                    )
            self._db.executescript(_SCHEMA_SQL)
            self._db.commit()
        except PilotDocumentStoreCorruptError:
            raise
        except (sqlite3.DatabaseError, OSError) as exc:
            raise PilotDocumentStoreCorruptError(
                "Pilot document store is corrupt or unreadable; refusing to open. "
                "No empty store was created; restore from backup or inspect the database before retrying."
            ) from exc

    def _require_open(self) -> None:
        if self._closed or self._db is None:
            raise PilotDocumentStoreError("Pilot document store is closed")

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._db is not None:
                self._db.close()
                self._db = None

    def _corrupt(self, detail: str) -> PilotDocumentStoreCorruptError:
        return PilotDocumentStoreCorruptError(detail)

    @staticmethod
    def _payload_json(record: dict[str, Any]) -> str:
        return json.dumps(record, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":"))

    def _load_record_locked(self, row: sqlite3.Row) -> dict[str, Any]:
        try:
            payload = row["payload"]
            if not isinstance(payload, str):
                raise ValueError("payload is not text")
            record = json.loads(payload)
            if not isinstance(record, dict):
                raise ValueError("payload is not an object")
            file_info = record.get("file")
            classification = record.get("classification")
            review_state = record.get("review_state")
            extraction = record.get("extraction")
            if not all(isinstance(value, dict) for value in (file_info, classification, review_state, extraction)):
                raise ValueError("payload sections missing")
            if record.get("tenant_id") != row["tenant_id"] or record.get("upload_id") != row["upload_id"]:
                raise ValueError("tenant/upload identity mismatch")
            if (file_info.get("filename") != row["filename"]
                    or file_info.get("format") != row["format"]
                    or file_info.get("sha256") != row["sha256"]
                    or int(file_info.get("size_bytes", -1)) != int(row["size_bytes"])):
                raise ValueError("file metadata mismatch")
            if (record.get("created_at") != row["created_at"]
                    or record.get("updated_at") != row["updated_at"]
                    or record.get("actor") != row["actor"]):
                raise ValueError("record timestamp/actor mismatch")
            if (review_state.get("status") != row["review_status"]
                    or review_state.get("reviewed_by") != row["reviewed_by"]
                    or review_state.get("reviewed_at") != row["reviewed_at"]
                    or review_state.get("review_note") != row["review_note"]):
                raise ValueError("review metadata mismatch")
            if (classification.get("destination") != row["destination"]
                    or bool(record.get("requires_human_review")) != bool(row["requires_human_review"])):
                raise ValueError("classification metadata mismatch")
            return record
        except (TypeError, ValueError, KeyError, json.JSONDecodeError) as exc:
            raise PilotDocumentStoreCorruptError(
                "Pilot document store contains corrupt or unreadable document metadata; refusing to return data."
            ) from exc

    def _read_row_locked(self, tenant_id: str, upload_id: str) -> sqlite3.Row | None:
        return self._db.execute(
            f"SELECT * FROM {_TABLE_NAME} WHERE tenant_id=? AND upload_id=?",
            (tenant_id, upload_id),
        ).fetchone()

    def ingest(
        self,
        tenant_id: Any,
        filename: Any,
        content: Any,
        *,
        content_type: Any = None,
        actor: Any = None,
    ) -> dict[str, Any]:
        """Run A289 validation/extraction/mapping and persist safe metadata.

        Returns the same structured success/error shape as A289's service, with
        the persisted record (including review state) on success.  Raw upload
        bytes and extracted cell rows/paragraph text are never written.
        """
        tenant = _require_tenant_id(tenant_id)
        actor_clean = _validate_actor(actor)
        self._require_open()
        processor = DocumentIngestionService(max_uploads_per_tenant=1)
        processed = processor.ingest(
            tenant, filename, content, content_type=content_type, actor=actor_clean,
        )
        if not processed.get("ok"):
            return {
                "ok": False,
                "tenant_id": tenant,
                "error": processed.get("error", {
                    "code": "document_rejected",
                    "message": "Document rejected; no upload metadata was stored.",
                    "status": 400,
                }),
                "stored": False,
            }
        now = _stamp()
        requires_review = bool(processed.get("requires_human_review", True))
        review_state = _initial_review_state(requires_review)
        record: dict[str, Any] = {
            "ok": True,
            "tenant_id": tenant,
            "upload_id": processed["upload_id"],
            "created_at": now,
            "updated_at": now,
            "actor": actor_clean,
            "file": deepcopy(processed["file"]),
            "extraction": _extraction_summary(processed["extraction"]),
            "classification": deepcopy(processed["classification"]),
            "review_state": review_state,
            "requires_human_review": requires_review,
            "applied": False,
        }
        payload = self._payload_json(record)
        payload_bytes = len(payload.encode("utf-8"))
        file_info = record["file"]
        classification = record["classification"]
        with self._lock:
            self._require_open()
            try:
                self._db.execute("BEGIN IMMEDIATE")
                row = self._db.execute(
                    f"SELECT COUNT(*), COALESCE(SUM(LENGTH(CAST(payload AS BLOB))), 0)"
                    f" FROM {_TABLE_NAME} WHERE tenant_id=?", (tenant,),
                ).fetchone()
                count, used_bytes = int(row[0]), int(row[1])
                if (count + 1 > self.max_uploads_per_tenant
                        or used_bytes + payload_bytes > self.max_bytes_per_tenant):
                    raise PilotDocumentQuotaExceeded(
                        "Document storage quota reached; no upload metadata was saved"
                    )
                self._db.execute(
                    f"INSERT INTO {_TABLE_NAME}("
                    " upload_id,tenant_id,created_at,updated_at,actor,filename,extension,"
                    " format,media_type,declared_content_type,size_bytes,sha256,"
                    " extraction_supported,destination,destination_confidence,"
                    " requires_human_review,review_status,reviewed_by,reviewed_at,"
                    " review_note,payload) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        record["upload_id"], tenant, record["created_at"], record["updated_at"],
                        actor_clean, file_info["filename"], file_info["extension"],
                        file_info["format"], file_info["media_type"], file_info.get("declared_content_type"),
                        int(file_info["size_bytes"]), file_info["sha256"],
                        1 if file_info.get("extraction_supported") else 0,
                        classification.get("destination"),
                        float(classification.get("destination_confidence", 0.0)),
                        1 if requires_review else 0,
                        review_state["status"], None, None, None, payload,
                    ),
                )
                self._db.commit()
            except PilotDocumentQuotaExceeded:
                self._db.rollback()
                raise
            except sqlite3.DatabaseError as exc:
                self._db.rollback()
                raise PilotDocumentStoreCorruptError(
                    "Pilot document store is corrupt or unreadable; ingest failed closed and nothing was saved."
                ) from exc
            except Exception:
                self._db.rollback()
                raise
        return deepcopy(record)

    def get_upload(self, tenant_id: Any, upload_id: Any) -> dict[str, Any] | None:
        """Return one own-tenant upload record, or None for missing/foreign ids."""
        tenant = _require_tenant_id(tenant_id)
        self._require_open()
        if not isinstance(upload_id, str) or not upload_id:
            return None
        with self._lock:
            self._require_open()
            try:
                row = self._read_row_locked(tenant, upload_id)
            except sqlite3.DatabaseError as exc:
                raise PilotDocumentStoreCorruptError(
                    "Pilot document store is corrupt or unreadable; read failed closed."
                ) from exc
            if row is None:
                return None
            return deepcopy(self._load_record_locked(row))

    def list_uploads(
        self,
        tenant_id: Any,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """List own-tenant uploads newest-first; foreign rows are never visible."""
        tenant = _require_tenant_id(tenant_id)
        self._require_open()
        try:
            limit = max(1, min(int(limit), MAX_DOCUMENT_LIST_LIMIT))
            offset = max(0, min(int(offset), MAX_DOCUMENT_LIST_OFFSET))
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("limit and offset must be integers") from exc
        with self._lock:
            self._require_open()
            try:
                rows = self._db.execute(
                    f"SELECT * FROM {_TABLE_NAME} WHERE tenant_id=?"
                    " ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
                    (tenant, limit, offset),
                ).fetchall()
            except sqlite3.DatabaseError as exc:
                raise PilotDocumentStoreCorruptError(
                    "Pilot document store is corrupt or unreadable; list failed closed."
                ) from exc
            return [deepcopy(self._load_record_locked(row)) for row in rows]

    def count_uploads(self, tenant_id: Any) -> int:
        tenant = _require_tenant_id(tenant_id)
        self._require_open()
        with self._lock:
            self._require_open()
            try:
                row = self._db.execute(
                    f"SELECT COUNT(*) FROM {_TABLE_NAME} WHERE tenant_id=?", (tenant,)
                ).fetchone()
                return int(row[0])
            except sqlite3.DatabaseError as exc:
                raise PilotDocumentStoreCorruptError(
                    "Pilot document store is corrupt or unreadable; count failed closed."
                ) from exc

    def delete_upload(self, tenant_id: Any, upload_id: Any) -> bool:
        """Delete one own-tenant upload; foreign/missing ids both return False."""
        tenant = _require_tenant_id(tenant_id)
        self._require_open()
        if not isinstance(upload_id, str) or not upload_id:
            return False
        with self._lock:
            self._require_open()
            try:
                self._db.execute("BEGIN IMMEDIATE")
                cursor = self._db.execute(
                    f"DELETE FROM {_TABLE_NAME} WHERE tenant_id=? AND upload_id=?",
                    (tenant, upload_id),
                )
                deleted = cursor.rowcount > 0
                self._db.commit()
                return deleted
            except sqlite3.DatabaseError as exc:
                self._db.rollback()
                raise PilotDocumentStoreCorruptError(
                    "Pilot document store is corrupt or unreadable; delete failed closed."
                ) from exc
            except Exception:
                self._db.rollback()
                raise

    def record_review(
        self,
        tenant_id: Any,
        upload_id: Any,
        *,
        status: Any,
        reviewer: Any,
        note: Any = None,
    ) -> dict[str, Any] | None:
        """Persist human review state for one own-tenant upload.

        Returns the updated record, or None for missing/foreign ids (the same
        response, so callers cannot probe another tenant's uploads).
        """
        tenant = _require_tenant_id(tenant_id)
        self._require_open()
        if status not in REVIEW_STATUSES:
            raise ValueError("status must be one of: " + ", ".join(REVIEW_STATUSES))
        reviewer_clean = _validate_reviewer(reviewer)
        note_clean = _validate_review_note(note)
        if not isinstance(upload_id, str) or not upload_id:
            return None
        with self._lock:
            self._require_open()
            try:
                self._db.execute("BEGIN IMMEDIATE")
                row = self._read_row_locked(tenant, upload_id)
                if row is None:
                    self._db.rollback()
                    return None
                record = self._load_record_locked(row)
                now = _stamp()
                reviewed = status in ("reviewed", "rejected")
                record["updated_at"] = now
                record["review_state"] = {
                    **record["review_state"],
                    "status": status,
                    "reviewed": reviewed,
                    "reviewed_by": reviewer_clean if reviewed else None,
                    "reviewed_at": now if reviewed else None,
                    "review_note": note_clean,
                }
                payload = self._payload_json(record)
                cursor = self._db.execute(
                    f"UPDATE {_TABLE_NAME} SET updated_at=?, review_status=?, reviewed_by=?,"
                    " reviewed_at=?, review_note=?, payload=?"
                    " WHERE tenant_id=? AND upload_id=?",
                    (
                        now, status,
                        reviewer_clean if reviewed else None,
                        now if reviewed else None,
                        note_clean, payload, tenant, upload_id,
                    ),
                )
                if cursor.rowcount != 1:
                    raise PilotDocumentStoreCorruptError(
                        "Pilot document store update affected an unexpected row count; update failed closed."
                    )
                self._db.commit()
                return deepcopy(record)
            except PilotDocumentStoreCorruptError:
                self._db.rollback()
                raise
            except sqlite3.DatabaseError as exc:
                self._db.rollback()
                raise PilotDocumentStoreCorruptError(
                    "Pilot document store is corrupt or unreadable; review update failed closed."
                ) from exc
            except Exception:
                self._db.rollback()
                raise

    # Explicit alias for callers using review-update terminology.
    update_review_state = record_review


__all__ = [
    "MAX_DOCUMENT_LIST_LIMIT",
    "MAX_DOCUMENT_LIST_OFFSET",
    "DEFAULT_MAX_DOCUMENTS_PER_TENANT",
    "DEFAULT_MAX_DOCUMENT_BYTES_PER_TENANT",
    "MAX_ACTOR_LENGTH",
    "MAX_REVIEW_NOTE",
    "REVIEW_STATUSES",
    "PilotDocumentStoreError",
    "PilotDocumentStoreCorruptError",
    "PilotDocumentQuotaExceeded",
    "PilotDocumentStore",
]

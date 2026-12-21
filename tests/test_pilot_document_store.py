"""A295 focused backend tests: durable pilot document-ingestion store.

Synthetic data only; stdlib unittest/tempfile/zipfile/sqlite3.  Exercises
metadata/mapping/review persistence across reopen, no raw bytes/secrets stored,
tenant-scoped get/list/delete/review isolation, quota enforcement, fail-closed
corrupt-store handling and coexistence with the existing private pilot.sqlite3.
"""
import ast
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
import unittest
import zipfile

from corridor_lifeline import pilot_document_store
from corridor_lifeline.pilot_document_ingestion import (
    TenantScopeError,
)
from corridor_lifeline.pilot_data import PilotStore


RUNWAY_HEADERS = [
    "site_id", "measured_at", "tank_capacity_l", "fuel_level_l", "burn_lph", "reserve_l",
]
SECRET_CELL = "SYNTHETIC-A295-CELL-SECRET-7f3c"
SECRET_PARAGRAPH = "SYNTHETIC-A295-PARAGRAPH-SECRET-9b2d"
RUNWAY_CSV = (
    ",".join(RUNWAY_HEADERS) + "\n"
    f"{SECRET_CELL},2026-12-21T06:00:00+08:00,500000,185000,4200,50000\n"
).encode("utf-8")
SECOND_CSV = (
    ",".join(RUNWAY_HEADERS) + "\n"
    "site-b,2026-12-21T07:00:00+08:00,500000,185000,4200,50000\n"
).encode("utf-8")
PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"


def docx_bytes(body_xml):
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '</Types>'
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f'<w:body>{body_xml}</w:body></w:document>'
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("word/document.xml", document)
    return out.getvalue()


class StoreFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "pilot.sqlite3"

    def tearDown(self):
        self.tmp.cleanup()

    def store(self, **kwargs):
        return pilot_document_store.PilotDocumentStore(self.path, **kwargs)


class PersistenceTests(StoreFixture):
    def test_ingest_persists_safe_metadata_mapping_review_and_survives_reopen(self):
        store = self.store()
        try:
            mode = stat.S_IMODE(os.stat(self.path).st_mode)
            self.assertEqual(mode, 0o600)
            result = store.ingest("tenant-a", "readings.csv", RUNWAY_CSV, actor="synthetic-user")
            self.assertTrue(result["ok"])
            self.assertEqual(result["tenant_id"], "tenant-a")
            self.assertEqual(result["actor"], "synthetic-user")
            self.assertTrue(result["upload_id"].startswith("upl_"))
            self.assertEqual(result["file"]["filename"], "readings.csv")
            self.assertEqual(result["file"]["format"], "csv")
            self.assertEqual(result["file"]["extension"], ".csv")
            self.assertEqual(result["file"]["size_bytes"], len(RUNWAY_CSV))
            self.assertEqual(len(result["file"]["sha256"]), 64)
            self.assertTrue(result["file"]["extraction_supported"])
            self.assertEqual(result["extraction"]["table_count"], 1)
            self.assertEqual(result["extraction"]["tables"][0]["headers"], RUNWAY_HEADERS)
            self.assertEqual(result["extraction"]["tables"][0]["row_count"], 1)
            self.assertEqual(result["extraction"]["tables"][0]["column_count"], 6)
            self.assertEqual(result["extraction"]["text_block_count"], 0)
            self.assertEqual(result["classification"]["destination"], "runway")
            self.assertFalse(result["classification"]["applied"])
            self.assertFalse(result["classification"]["values_modified"])
            self.assertEqual(result["review_state"]["status"], "mapping_proposed")
            self.assertFalse(result["review_state"]["reviewed"])
            self.assertFalse(result["requires_human_review"])
            self.assertFalse(result["applied"])
            # Never raw bytes, extracted cell rows or cell secrets in DB/payload.
            raw_db = self.path.read_bytes()
            self.assertNotIn(SECRET_CELL.encode(), raw_db)
            self.assertNotIn(RUNWAY_CSV, raw_db)
            self.assertNotIn(b"rows", json.dumps(result["extraction"]).encode())
            with sqlite3.connect(self.path) as db:
                payload = db.execute("SELECT payload FROM pilot_document_uploads").fetchone()[0]
            self.assertNotIn(SECRET_CELL, payload)
            self.assertNotIn("rows", json.loads(payload)["extraction"])
            upload_id = result["upload_id"]
        finally:
            store.close()
        reopened = self.store()
        try:
            self.assertEqual(reopened.get_upload("tenant-a", upload_id), result)
            self.assertEqual(reopened.list_uploads("tenant-a"), [result])
            self.assertEqual(reopened.count_uploads("tenant-a"), 1)
        finally:
            reopened.close()

    def test_ambiguous_unmapped_upload_gets_pending_review_failure_state(self):
        raw = (
            "site_id,fuel_level_l,status,notes\n"
            f"site-a,185000,unknown,{SECRET_CELL}\n"
        ).encode("utf-8")
        store = self.store()
        try:
            result = store.ingest("tenant-a", "mixed.csv", raw)
            self.assertTrue(result["ok"])
            self.assertTrue(result["requires_human_review"])
            self.assertEqual(result["review_state"]["status"], "pending_review")
            self.assertFalse(result["review_state"]["reviewed"])
            proposals = result["classification"]["proposals"][0]
            self.assertIn("status", proposals["ambiguous_columns"])
            self.assertIn("notes", proposals["unmapped_columns"])
            self.assertTrue(proposals["requires_human_review"])
            self.assertFalse(result["classification"]["applied"])
            self.assertNotIn(SECRET_CELL, self.path.read_bytes().decode("latin-1"))
            upload_id = result["upload_id"]
        finally:
            store.close()
        reopened = self.store()
        try:
            fetched = reopened.get_upload("tenant-a", upload_id)
            self.assertEqual(fetched["review_state"]["status"], "pending_review")
            self.assertTrue(fetched["classification"]["proposals"][0]["requires_human_review"])
        finally:
            reopened.close()

    def test_docx_persists_only_summary_headers_and_counts_not_paragraphs_or_cells(self):
        body = (
            f'<w:p><w:r><w:t>{SECRET_PARAGRAPH}</w:t></w:r></w:p>'
            '<w:tbl><w:tr>'
            '<w:tc><w:p><w:r><w:t>fleet_id</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t>vehicle_id</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t>vehicle_type</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t>fleet_status</w:t></w:r></w:p></w:tc></w:tr>'
            '<w:tr>'
            '<w:tc><w:p><w:r><w:t>fleet-a</w:t></w:r></w:p></w:tc>'
            f'<w:tc><w:p><w:r><w:t>{SECRET_CELL}</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t>road-train</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t>active</w:t></w:r></w:p></w:tc></w:tr>'
            '</w:tbl>'
        )
        raw = docx_bytes(body)
        store = self.store()
        try:
            result = store.ingest("tenant-a", "fleet.docx", raw)
            self.assertTrue(result["ok"])
            self.assertEqual(result["extraction"]["format"], "docx")
            self.assertEqual(result["extraction"]["table_count"], 1)
            self.assertEqual(result["extraction"]["tables"][0]["headers"], [
                "fleet_id", "vehicle_id", "vehicle_type", "fleet_status",
            ])
            self.assertEqual(result["extraction"]["tables"][0]["row_count"], 1)
            self.assertEqual(result["extraction"]["text_block_count"], 1)
            self.assertEqual(result["classification"]["destination"], "fleet")
            raw_db = self.path.read_bytes()
            self.assertNotIn(SECRET_CELL.encode(), raw_db)
            self.assertNotIn(SECRET_PARAGRAPH.encode(), raw_db)
            self.assertNotIn(b"road-train", raw_db)
            self.assertNotIn(b"Paragraph", raw_db)
        finally:
            store.close()

    def test_shared_pilot_sqlite_coexists_with_pilot_store_and_survives_reopen(self):
        pilot = PilotStore(self.path)
        self.assertEqual(pilot.list_readings("tenant-a"), [])
        pilot.close()
        store = self.store()
        try:
            result = store.ingest("tenant-a", "readings.csv", RUNWAY_CSV)
            upload_id = result["upload_id"]
        finally:
            store.close()
        reopened_pilot = PilotStore(self.path)
        reopened_store = self.store()
        try:
            self.assertEqual(reopened_pilot.list_readings("tenant-a"), [])
            self.assertEqual(reopened_store.get_upload("tenant-a", upload_id), result)
            with sqlite3.connect(self.path) as db:
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({"pilot_readings", "pilot_audit", "pilot_document_uploads"} <= tables)
        finally:
            reopened_store.close()
            reopened_pilot.close()

    def test_ingest_error_paths_are_structured_not_stored_and_do_not_echo_payload(self):
        store = self.store()
        try:
            cases = [
                ("tool.exe", b"MZ\x90\x00", "executable_not_allowed"),
                ("archive.zip", b"PK\x03\x04", "archive_not_allowed"),
                ("report.pdf", PDF_BYTES, "unsupported_document_type"),
                ("bad.csv", b"site_id,notes\nsite-a,one,extra\n", "invalid_document"),
                ("bad.csv", f"site_id,notes\nsite-a,{SECRET_CELL}\x00bad\n".encode("utf-8"), "invalid_document"),
            ]
            for filename, data, expected in cases:
                with self.subTest(filename=filename, expected=expected):
                    result = store.ingest("tenant-a", filename, data)
                    self.assertFalse(result["ok"])
                    self.assertFalse(result["stored"])
                    self.assertEqual(result["error"]["code"], expected)
                    self.assertNotIn(SECRET_CELL, json.dumps(result))
            self.assertEqual(store.count_uploads("tenant-a"), 0)
            with self.assertRaises(TenantScopeError):
                store.ingest("", "readings.csv", RUNWAY_CSV)
            with self.assertRaises(TenantScopeError):
                store.ingest("tenant-a", "readings.csv", RUNWAY_CSV, actor="bad\nactor")
        finally:
            store.close()


class TenantIsolationTests(StoreFixture):
    def test_foreign_get_list_delete_and_count_are_indistinguishable_from_missing(self):
        store = self.store()
        try:
            a = store.ingest("tenant-a", "a.csv", RUNWAY_CSV)
            b = store.ingest("tenant-b", "b.csv", SECOND_CSV)
            self.assertTrue(a["ok"] and b["ok"])
            self.assertNotEqual(a["upload_id"], b["upload_id"])
            self.assertEqual([u["upload_id"] for u in store.list_uploads("tenant-a")], [a["upload_id"]])
            self.assertEqual([u["upload_id"] for u in store.list_uploads("tenant-b")], [b["upload_id"]])
            self.assertEqual(store.count_uploads("tenant-a"), 1)
            self.assertEqual(store.count_uploads("tenant-b"), 1)
            self.assertEqual(store.count_uploads("tenant-c"), 0)
            self.assertIsNone(store.get_upload("tenant-a", b["upload_id"]))
            self.assertIsNone(store.get_upload("tenant-a", "upl_missing"))
            self.assertIsNone(store.get_upload("tenant-b", a["upload_id"]))
            self.assertIsNone(store.get_upload("tenant-c", a["upload_id"]))
            self.assertFalse(store.delete_upload("tenant-a", b["upload_id"]))
            self.assertFalse(store.delete_upload("tenant-a", "upl_missing"))
            self.assertFalse(store.delete_upload("tenant-c", a["upload_id"]))
            self.assertIsNotNone(store.get_upload("tenant-b", b["upload_id"]))
            self.assertIsNotNone(store.get_upload("tenant-a", a["upload_id"]))
            fetched = store.get_upload("tenant-a", a["upload_id"])
            fetched["tenant_id"] = "tenant-b"
            self.assertEqual(store.get_upload("tenant-a", a["upload_id"])["tenant_id"], "tenant-a")
            self.assertTrue(store.delete_upload("tenant-a", a["upload_id"]))
            self.assertFalse(store.delete_upload("tenant-a", a["upload_id"]))
            self.assertIsNone(store.get_upload("tenant-a", a["upload_id"]))
            self.assertEqual(store.count_uploads("tenant-a"), 0)
            self.assertEqual(store.count_uploads("tenant-b"), 1)
        finally:
            store.close()

    def test_review_state_is_persisted_reopen_safe_and_foreign_get_is_none(self):
        store = self.store()
        try:
            result = store.ingest("tenant-a", "readings.csv", RUNWAY_CSV)
            upload_id = result["upload_id"]
            updated = store.record_review(
                "tenant-a", upload_id, status="reviewed", reviewer="synthetic-reviewer",
                note="mapping checked; values untouched",
            )
            self.assertIsNotNone(updated)
            self.assertEqual(updated["review_state"]["status"], "reviewed")
            self.assertTrue(updated["review_state"]["reviewed"])
            self.assertEqual(updated["review_state"]["reviewed_by"], "synthetic-reviewer")
            self.assertEqual(updated["review_state"]["review_note"], "mapping checked; values untouched")
            self.assertIsNotNone(updated["review_state"]["reviewed_at"])
            self.assertFalse(updated["applied"])
            self.assertEqual(updated["classification"], result["classification"])
            self.assertIsNone(store.record_review(
                "tenant-b", upload_id, status="rejected", reviewer="synthetic-reviewer",
            ))
            self.assertIsNone(store.record_review(
                "tenant-a", "upl_missing", status="rejected", reviewer="synthetic-reviewer",
            ))
            self.assertEqual(store.get_upload("tenant-a", upload_id)["review_state"]["status"], "reviewed")
            for bad_status in ("applied", "approved", "", None):
                with self.assertRaises(ValueError):
                    store.record_review("tenant-a", upload_id, status=bad_status, reviewer="synthetic-reviewer")
            for bad_reviewer in ("", "  ", "bad\nreviewer", None, "x" * 201):
                with self.assertRaises(ValueError):
                    store.record_review("tenant-a", upload_id, status="reviewed", reviewer=bad_reviewer)
            with self.assertRaises(ValueError):
                store.record_review(
                    "tenant-a", upload_id, status="reviewed", reviewer="synthetic-reviewer",
                    note="bad\x00note",
                )
            with self.assertRaises(TenantScopeError):
                store.record_review(None, upload_id, status="reviewed", reviewer="synthetic-reviewer")
            rejected = store.record_review(
                "tenant-a", upload_id, status="rejected", reviewer="synthetic-reviewer", note="reject",
            )
            self.assertTrue(rejected["review_state"]["reviewed"])
            self.assertEqual(rejected["review_state"]["reviewed_by"], "synthetic-reviewer")
            self.assertIsNotNone(rejected["review_state"]["reviewed_at"])
            reopened_status = rejected["review_state"]["status"]
        finally:
            store.close()
        reopened = self.store()
        try:
            fetched = reopened.get_upload("tenant-a", upload_id)
            self.assertEqual(fetched["review_state"]["status"], reopened_status)
            self.assertEqual(fetched["review_state"]["review_note"], "reject")
            self.assertEqual(fetched["classification"], result["classification"])
        finally:
            reopened.close()


class QuotaAndCorruptionTests(StoreFixture):
    def test_row_and_byte_quotas_enforced_atomically_per_tenant_and_across_reopen(self):
        store = self.store(max_uploads_per_tenant=1)
        try:
            first = store.ingest("tenant-a", "a.csv", RUNWAY_CSV)
            self.assertTrue(first["ok"])
            with self.assertRaises(pilot_document_store.PilotDocumentQuotaExceeded) as caught:
                store.ingest("tenant-a", "a2.csv", SECOND_CSV)
            self.assertEqual(caught.exception.code, "pilot_document_quota_exceeded")
            self.assertEqual(store.count_uploads("tenant-a"), 1)
            self.assertEqual(store.get_upload("tenant-a", first["upload_id"]), first)
            other = store.ingest("tenant-b", "b.csv", SECOND_CSV)
            self.assertTrue(other["ok"])
            self.assertEqual(store.count_uploads("tenant-b"), 1)
        finally:
            store.close()
        reopened = self.store(max_uploads_per_tenant=1)
        try:
            self.assertEqual(reopened.count_uploads("tenant-a"), 1)
            with self.assertRaises(pilot_document_store.PilotDocumentQuotaExceeded):
                reopened.ingest("tenant-a", "a3.csv", SECOND_CSV)
            self.assertEqual(reopened.count_uploads("tenant-a"), 1)
        finally:
            reopened.close()
        byte_path = Path(self.tmp.name) / "tiny.sqlite3"
        tiny = pilot_document_store.PilotDocumentStore(byte_path, max_bytes_per_tenant=64)
        try:
            with self.assertRaises(pilot_document_store.PilotDocumentQuotaExceeded):
                tiny.ingest("tenant-a", "a.csv", RUNWAY_CSV)
            self.assertEqual(tiny.count_uploads("tenant-a"), 0)
            self.assertIsNone(tiny.get_upload("tenant-a", "upl_any"))
        finally:
            tiny.close()
        tiny_reopened = pilot_document_store.PilotDocumentStore(byte_path, max_bytes_per_tenant=64)
        try:
            self.assertEqual(tiny_reopened.count_uploads("tenant-a"), 0)
        finally:
            tiny_reopened.close()

    def test_corrupt_or_foreign_database_fails_closed_with_clear_error(self):
        self.path.write_bytes(b"this is not a sqlite database at all\n" * 4)
        original = self.path.read_bytes()
        with self.assertRaises(pilot_document_store.PilotDocumentStoreCorruptError) as caught:
            self.store()
        self.assertEqual(caught.exception.code, "pilot_document_store_corrupt")
        self.assertIn("corrupt or unreadable", str(caught.exception))
        self.assertIn("refusing to open", str(caught.exception))
        self.assertEqual(self.path.read_bytes(), original)
        schema_path = Path(self.tmp.name) / "schema.sqlite3"
        with sqlite3.connect(schema_path) as db:
            db.execute("CREATE TABLE pilot_document_uploads (upload_id TEXT)")
        with self.assertRaises(pilot_document_store.PilotDocumentStoreCorruptError) as caught:
            pilot_document_store.PilotDocumentStore(schema_path)
        self.assertIn("schema", str(caught.exception).lower())

    def test_corrupt_store_after_close_and_corrupt_payload_fail_closed(self):
        store = self.store()
        result = store.ingest("tenant-a", "readings.csv", RUNWAY_CSV)
        upload_id = result["upload_id"]
        store.close()
        original = self.path.read_bytes()
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE pilot_document_uploads SET payload=? WHERE upload_id=?", ("{broken json", upload_id))
        corrupt_payload_path = self.path.read_bytes()
        self.assertNotEqual(original, corrupt_payload_path)
        reopened = pilot_document_store.PilotDocumentStore(self.path)
        try:
            with self.assertRaises(pilot_document_store.PilotDocumentStoreCorruptError) as caught:
                reopened.get_upload("tenant-a", upload_id)
            self.assertIn("corrupt or unreadable", str(caught.exception))
            with self.assertRaises(pilot_document_store.PilotDocumentStoreCorruptError):
                reopened.list_uploads("tenant-a")
            with self.assertRaises(pilot_document_store.PilotDocumentStoreCorruptError):
                reopened.record_review(
                    "tenant-a", upload_id, status="reviewed", reviewer="synthetic-reviewer",
                )
        finally:
            reopened.close()
        corrupt_file = Path(self.tmp.name) / "corrupt.sqlite3"
        writer = pilot_document_store.PilotDocumentStore(corrupt_file)
        writer.ingest("tenant-a", "readings.csv", RUNWAY_CSV)
        writer.close()
        corrupt_file.write_bytes(b"garbage after a valid store\n")
        with self.assertRaises(pilot_document_store.PilotDocumentStoreCorruptError):
            pilot_document_store.PilotDocumentStore(corrupt_file)

    def test_invalid_constructor_limits_and_closed_store_errors(self):
        with self.assertRaises(ValueError):
            self.store(max_uploads_per_tenant=0)
        with self.assertRaises(ValueError):
            self.store(max_bytes_per_tenant=-1)
        store = self.store()
        store.close()
        store.close()
        with self.assertRaises(pilot_document_store.PilotDocumentStoreError):
            store.get_upload("tenant-a", "upl_x")
        with self.assertRaises(pilot_document_store.PilotDocumentStoreError):
            store.ingest("tenant-a", "readings.csv", RUNWAY_CSV)

    def test_list_limits_clamped_and_newest_first(self):
        store = self.store()
        try:
            first = store.ingest("tenant-a", "a.csv", RUNWAY_CSV)
            second = store.ingest("tenant-a", "b.csv", SECOND_CSV)
            all_items = store.list_uploads("tenant-a")
            self.assertEqual([item["upload_id"] for item in all_items], [second["upload_id"], first["upload_id"]])
            self.assertEqual(len(store.list_uploads("tenant-a", limit=1)), 1)
            self.assertEqual(store.list_uploads("tenant-a", limit=1)[0]["upload_id"], second["upload_id"])
            self.assertEqual(store.list_uploads("tenant-a", limit=1, offset=1)[0]["upload_id"], first["upload_id"])
            with self.assertRaises(ValueError):
                store.list_uploads("tenant-a", limit="not-an-int")
        finally:
            store.close()

    def test_module_imports_are_stdlib_plus_existing_pilot_modules_only(self):
        tree = ast.parse(Path(pilot_document_store.__file__).read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imported.add(node.module.split(".")[0])
        allowed = set(getattr(sys, "stdlib_module_names", ())) | {"__future__", "corridor_lifeline"}
        self.assertTrue(imported <= allowed, imported - allowed)


if __name__ == "__main__":
    unittest.main()

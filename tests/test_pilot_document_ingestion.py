"""A289 focused backend tests: pilot document-upload ingestion.

Synthetic data only; stdlib unittest/zipfile/XML fixtures; no package installs,
network/provider calls or buyer contact.  Exercises safe upload validation,
native CSV/XLSX/DOCX extraction, PDF's clear unsupported-extraction error,
column-mapping classifier confidence/human-review flags without value invention,
and tenant-scoped ingestion isolation.
"""
import ast
import io
import json
from pathlib import Path
import sys
import unittest
from unittest import mock
import zipfile

from corridor_lifeline import pilot_document_ingestion as ingestion


RUNWAY_HEADERS = [
    "site_id", "measured_at", "tank_capacity_l", "fuel_level_l", "burn_lph", "reserve_l",
]
RUNWAY_ROW = "site-a,2026-12-21T06:00:00+08:00,500000,185000,4200,50000"
RUNWAY_CSV = (",".join(RUNWAY_HEADERS) + "\n" + RUNWAY_ROW + "\n").encode("utf-8")
PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"


def zip_bytes(parts):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in parts.items():
            zf.writestr(name, data if isinstance(data, bytes) else data.encode("utf-8"))
    return out.getvalue()


def make_xlsx(sheets, *, shared_xml="", extra=None, content_types_patch=None):
    """Build a minimal macro-free XLSX package (no third-party library)."""
    sheet_overrides = "".join(
        f'<Override PartName="/xl/worksheets/sheet{index}.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        for index in range(1, len(sheets) + 1)
    )
    shared_override = (
        '<Override PartName="/xl/sharedStrings.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
        if shared_xml else ""
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        f'{sheet_overrides}{shared_override}</Types>'
    )
    if content_types_patch:
        content_types = content_types_patch(content_types)
    workbook_sheets = "".join(
        f'<sheet name="{name}" sheetId="{index}" r:id="rId{index}"/>'
        for index, (name, _rows_xml) in enumerate(sheets, start=1)
    )
    rels = "".join(
        f'<Relationship Id="rId{index}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        f'Target="worksheets/sheet{index}.xml"/>'
        for index in range(1, len(sheets) + 1)
    )
    parts = {
        "[Content_Types].xml": content_types,
        "xl/workbook.xml": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets>{workbook_sheets}</sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'{rels}</Relationships>'
        ),
    }
    if shared_xml:
        parts["xl/sharedStrings.xml"] = shared_xml
    for index, (_name, rows_xml) in enumerate(sheets, start=1):
        parts[f"xl/worksheets/sheet{index}.xml"] = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData>{rows_xml}</sheetData></worksheet>'
        )
    if extra:
        parts.update(extra)
    return zip_bytes(parts)


def make_docx(body_xml, *, extra=None):
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '</Types>'
    )
    parts = {
        "[Content_Types].xml": content_types,
        "word/document.xml": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f'<w:body>{body_xml}</w:body></w:document>'
        ),
    }
    if extra:
        parts.update(extra)
    return zip_bytes(parts)


class ValidationTests(unittest.TestCase):
    def test_valid_csv_returns_safe_metadata_and_no_raw_bytes(self):
        validated = ingestion.validate_upload(
            "Pilot Upload (1).CSV", RUNWAY_CSV, content_type="text/csv; charset=utf-8",
        )
        self.assertEqual(validated.format, "csv")
        self.assertEqual(validated.extension, ".csv")
        self.assertEqual(validated.media_type, "text/csv")
        self.assertEqual(validated.safe_filename, "Pilot Upload (1).CSV")
        self.assertEqual(validated.size_bytes, len(RUNWAY_CSV))
        self.assertTrue(validated.extraction_supported)
        metadata = validated.to_dict()
        self.assertNotIn("content", metadata)
        self.assertNotIn(RUNWAY_ROW, json.dumps(metadata))
        self.assertEqual(len(metadata["sha256"]), 64)

    def test_rejects_bad_names_empty_oversized_and_type_mismatch(self):
        cases = [
            ("", RUNWAY_CSV, "invalid_filename"),
            ("../escape.csv", RUNWAY_CSV, "invalid_filename"),
            ("dir/escape.csv", RUNWAY_CSV, "invalid_filename"),
            ("dir\\escape.csv", RUNWAY_CSV, "invalid_filename"),
            ("hidden.csv ", RUNWAY_CSV, "invalid_filename"),
            (".hidden.csv", RUNWAY_CSV, "invalid_filename"),
            ("bad\x00name.csv", RUNWAY_CSV, "invalid_filename"),
            ("report.txt", RUNWAY_CSV, "unsupported_file_type"),
            ("report.csv", b"", "empty_file"),
            ("report.csv", b"a" * (ingestion.MAX_UPLOAD_BYTES + 1), "file_too_large"),
            ("report.csv", RUNWAY_CSV, "content_type_mismatch"),
        ]
        for filename, data, expected in cases:
            kwargs = {"content_type": "application/x-msdownload"} if expected == "content_type_mismatch" else {}
            with self.subTest(filename=filename, expected=expected):
                with self.assertRaises(ingestion.UploadValidationError) as caught:
                    ingestion.validate_upload(filename, data, **kwargs)
                self.assertEqual(caught.exception.code, expected)

    def test_rejects_executables_scripts_and_archives_by_extension_and_magic(self):
        cases = [
            ("tool.exe", b"MZ\x90\x00", "executable_not_allowed"),
            ("tool.csv", b"MZ\x90\x00not csv", "executable_not_allowed"),
            ("elf.csv", b"\x7fELF" + b"\x00" * 16, "executable_not_allowed"),
            ("script.csv", b"#!/bin/sh\necho hi\n", "executable_not_allowed"),
            ("report.exe.csv", RUNWAY_CSV, "executable_not_allowed"),
            ("archive.zip", b"PK\x03\x04", "archive_not_allowed"),
            ("archive.tar.gz", b"\x1f\x8b\x08\x00", "archive_not_allowed"),
            ("notes.csv", b"\x1f\x8b\x08\x00compressed", "archive_not_allowed"),
            ("legacy.xls", b"legacy bytes", "unsafe_document_type"),
            ("macro.xlsm", b"macro bytes", "unsafe_document_type"),
            ("legacy.csv", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1legacy", "unsafe_document_type"),
            ("bad.csv", b"site_id,notes\ns1,\x00binary\n", "invalid_document"),
            ("bad.csv", b"site_id,notes\ns1,\xff\xfe\n", "invalid_encoding"),
            ("plain.xlsx", b"not a zip package", "invalid_document"),
            ("plain.docx", b"not a zip package", "invalid_document"),
            ("generic.xlsx", zip_bytes({"hello.txt": b"hello"}), "invalid_document"),
            ("generic.pdf", zip_bytes({"hello.txt": b"hello"}), "archive_not_allowed"),
        ]
        for filename, data, expected in cases:
            with self.subTest(filename=filename, expected=expected):
                with self.assertRaises(ingestion.UploadValidationError) as caught:
                    ingestion.validate_upload(filename, data)
                self.assertEqual(caught.exception.code, expected)
                self.assertNotIn("MZ", str(caught.exception))

    def test_rejects_macro_embedded_and_unsafe_ooxml_packages(self):
        xlsx = make_xlsx([("Sites", '<row r="1"><c r="A1" t="inlineStr"><is><t>site_id</t></is></c></row>')])
        macro = make_xlsx(
            [("Sites", '<row r="1"><c r="A1" t="inlineStr"><is><t>site_id</t></is></c></row>')],
            extra={"xl/vbaProject.bin": b"macro"},
        )
        traversal = make_xlsx(
            [("Sites", '<row r="1"><c r="A1" t="inlineStr"><is><t>site_id</t></is></c></row>')],
            extra={"../evil.xml": b"<evil/>"},
        )
        with mock.patch.object(ingestion, "MAX_ZIP_UNCOMPRESSED_BYTES", 1024):
            bomb = make_xlsx(
                [("Sites", '<row r="1"><c r="A1" t="inlineStr"><is><t>site_id</t></is></c></row>')],
                extra={"xl/media/large.bin": b"A" * 4096},
            )
            with self.assertRaises(ingestion.UploadValidationError) as caught:
                ingestion.validate_upload("bomb.xlsx", bomb)
            self.assertEqual(caught.exception.code, "upload_limits_exceeded")
        with self.assertRaises(ingestion.UploadValidationError) as caught:
            ingestion.validate_upload("macro.xlsx", macro)
        self.assertEqual(caught.exception.code, "unsafe_document")
        with self.assertRaises(ingestion.UploadValidationError) as caught:
            ingestion.validate_upload("traversal.xlsx", traversal)
        self.assertEqual(caught.exception.code, "archive_not_allowed")
        docx_macro = make_docx(
            '<w:p><w:r><w:t>safe text</w:t></w:r></w:p>',
            extra={"word/vbaProject.bin": b"macro"},
        )
        docx_embed = make_docx(
            '<w:p><w:r><w:t>safe text</w:t></w:r></w:p>',
            extra={"word/embeddings/oleObject1.bin": b"embedded"},
        )
        for filename, data in (("macro.docx", docx_macro), ("embed.docx", docx_embed)):
            with self.subTest(filename=filename):
                with self.assertRaises(ingestion.UploadValidationError) as caught:
                    ingestion.validate_upload(filename, data)
                self.assertEqual(caught.exception.code, "unsafe_document")

    def test_pdf_validation_and_clear_unsupported_extraction_error(self):
        validated = ingestion.validate_upload("site-report.pdf", PDF_BYTES, content_type="application/pdf")
        self.assertEqual(validated.format, "pdf")
        self.assertFalse(validated.extraction_supported)
        with self.assertRaises(ingestion.UnsupportedDocumentError) as caught:
            ingestion.extract_document("site-report.pdf", PDF_BYTES)
        self.assertEqual(caught.exception.code, "unsupported_document_type")
        self.assertIn("PDF", str(caught.exception))
        self.assertIn("no declared PDF parser", str(caught.exception))
        self.assertIn("no packages were installed", str(caught.exception))
        with self.assertRaises(ingestion.UploadValidationError) as caught:
            ingestion.validate_upload("active.pdf", b"%PDF-1.4\n/JavaScript alert(1)\n%%EOF\n")
        self.assertEqual(caught.exception.code, "unsafe_document")
        with self.assertRaises(ingestion.UploadValidationError) as caught:
            ingestion.validate_upload("notpdf.pdf", b"plain text")
        self.assertEqual(caught.exception.code, "invalid_document")


class ExtractionTests(unittest.TestCase):
    def test_csv_extraction_preserves_exact_cells_quotes_newlines_and_blanks(self):
        text = (
            "site_id,notes,fuel_level_l\n"
            'site-a,"tank, main",185000\n'
            'site-b,"line1\nline2",\n'
            "site-c,  padded  ,0\n"
        )
        result = ingestion.extract_document("readings.csv", text.encode("utf-8"))
        self.assertEqual(result.format, "csv")
        self.assertEqual(len(result.tables), 1)
        table = result.tables[0]
        self.assertEqual(table.headers, ["site_id", "notes", "fuel_level_l"])
        self.assertEqual(table.rows, [
            ["site-a", "tank, main", "185000"],
            ["site-b", "line1\nline2", ""],
            ["site-c", "  padded  ", "0"],
        ])
        self.assertEqual(result.warnings, [])
        self.assertEqual(table.to_dict()["row_count"], 3)

    def test_csv_delimiter_variants_and_limits(self):
        for delimiter in (";", "\t", "|"):
            text = delimiter.join(RUNWAY_HEADERS) + "\n" + delimiter.join(RUNWAY_ROW.split(",")) + "\n"
            result = ingestion.extract_document("readings.csv", text.encode("utf-8"))
            self.assertEqual(result.tables[0].headers, RUNWAY_HEADERS)
            self.assertEqual(result.tables[0].rows, [RUNWAY_ROW.split(",")])
        ragged = b"site_id,measured_at\nsite-a,2026-12-21T06:00:00+08:00,extra\n"
        with self.assertRaises(ingestion.DocumentExtractionError) as caught:
            ingestion.extract_document("ragged.csv", ragged)
        self.assertEqual(caught.exception.code, "invalid_document")
        too_many_rows = ("a,b\n" + "1,2\n" * (ingestion.MAX_ROWS + 1)).encode("utf-8")
        with self.assertRaises(ingestion.DocumentExtractionError) as caught:
            ingestion.extract_document("rows.csv", too_many_rows)
        self.assertEqual(caught.exception.code, "upload_limits_exceeded")
        too_many_columns = (",".join(f"c{i}" for i in range(ingestion.MAX_COLUMNS + 1)) + "\n").encode("utf-8")
        with self.assertRaises(ingestion.DocumentExtractionError) as caught:
            ingestion.extract_document("cols.csv", too_many_columns)
        self.assertEqual(caught.exception.code, "upload_limits_exceeded")

    def test_xlsx_native_extraction_shared_inline_numbers_cache_and_sheets(self):
        shared_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="6" uniqueCount="6">'
            '<si><t>site_id</t></si><si><t>measured_at</t></si>'
            '<si><t>tank_capacity_l</t></si><si><t>fuel_level_l</t></si>'
            '<si><t>reserve_l</t></si><si><t>north &amp; west</t></si></sst>'
        )
        sheet1_rows = (
            '<row r="1">'
            '<c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c>'
            '<c r="C1" t="s"><v>2</v></c><c r="D1" t="s"><v>3</v></c>'
            '<c r="E1" t="s"><v>4</v></c></row>'
            '<row r="2">'
            '<c r="A2" t="inlineStr"><is><t>site-inline</t></is></c>'
            '<c r="B2" t="inlineStr"><is><t>2026-12-21T06:00:00+08:00</t></is></c>'
            '<c r="C2"><v>500000</v></c><c r="D2"><f>C2*0.37</f><v>185000</v></c>'
            '<c r="E2" t="s"><v>5</v></c></row>'
            '<row r="3">'
            '<c r="A3" t="inlineStr"><is><t>site-blank</t></is></c>'
            '<c r="B3" t="inlineStr"><is><t>2026-12-21T07:00:00+08:00</t></is></c>'
            '<c r="C3"><v>500000</v></c><c r="D3"><f>C3*0.38</f></c></row>'
        )
        sheet2_rows = (
            '<row r="1"><c r="A1" t="inlineStr"><is><t>fleet_id</t></is></c>'
            '<c r="B1" t="inlineStr"><is><t>vehicle_id</t></is></c></row>'
            '<row r="2"><c r="A2" t="inlineStr"><is><t>fleet-a</t></is></c>'
            '<c r="B2" t="inlineStr"><is><t>truck-1</t></is></c></row>'
        )
        workbook = make_xlsx(
            [("Sites", sheet1_rows), ("Fleet", sheet2_rows)],
            shared_xml=shared_xml,
        )
        result = ingestion.extract_document("pilot.xlsx", workbook)
        self.assertEqual(result.format, "xlsx")
        self.assertEqual([table.name for table in result.tables], ["Sites", "Fleet"])
        sites, fleet = result.tables
        self.assertEqual(sites.headers, ["site_id", "measured_at", "tank_capacity_l", "fuel_level_l", "reserve_l"])
        self.assertEqual(sites.rows, [
            ["site-inline", "2026-12-21T06:00:00+08:00", "500000", "185000", "north & west"],
            ["site-blank", "2026-12-21T07:00:00+08:00", "500000", "", ""],
        ])
        self.assertEqual(fleet.headers, ["fleet_id", "vehicle_id"])
        self.assertEqual(fleet.rows, [["fleet-a", "truck-1"]])
        self.assertTrue(any("formula without a cached value" in warning for warning in result.warnings))
        # The formula-without-cache cell is blank, not invented.
        self.assertEqual(sites.rows[1][3], "")

    def test_xlsx_malformed_worksheet_is_rejected(self):
        bad = make_xlsx([("Sites", "<row r=\"1\"><c r=\"A1\"")])
        with self.assertRaises(ingestion.DocumentExtractionError) as caught:
            ingestion.extract_document("bad.xlsx", bad)
        self.assertEqual(caught.exception.code, "invalid_document")

    def test_docx_extracts_paragraphs_and_tables(self):
        body = (
            '<w:p><w:r><w:t>Pilot fleet snapshot</w:t></w:r></w:p>'
            '<w:tbl>'
            '<w:tr><w:tc><w:p><w:r><w:t>fleet_id</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t>vehicle_id</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t>notes</w:t></w:r></w:p></w:tc></w:tr>'
            '<w:tr><w:tc><w:p><w:r><w:t>fleet-a</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t>truck-1</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t></w:t></w:r></w:p></w:tc></w:tr>'
            '</w:tbl>'
            '<w:p><w:r><w:t>End of synthetic note</w:t></w:r></w:p>'
        )
        result = ingestion.extract_document("fleet.docx", make_docx(body))
        self.assertEqual(result.format, "docx")
        self.assertEqual(result.text_blocks, ["Pilot fleet snapshot", "End of synthetic note"])
        self.assertEqual(len(result.tables), 1)
        table = result.tables[0]
        self.assertEqual(table.headers, ["fleet_id", "vehicle_id", "notes"])
        self.assertEqual(table.rows, [["fleet-a", "truck-1", ""]])

    def test_docx_plain_text_has_no_invented_table(self):
        result = ingestion.extract_document(
            "note.docx", make_docx('<w:p><w:r><w:t>Only a paragraph.</w:t></w:r></w:p>'),
        )
        self.assertEqual(result.tables, [])
        self.assertEqual(result.text_blocks, ["Only a paragraph."])


class ClassifierTests(unittest.TestCase):
    def test_runway_headers_proposed_with_confidence_and_no_review_flags(self):
        proposal = ingestion.propose_column_mappings(RUNWAY_HEADERS)
        self.assertEqual(proposal["destination"], "runway")
        self.assertEqual(proposal["ambiguous_columns"], [])
        self.assertEqual(proposal["unmapped_columns"], [])
        self.assertEqual(proposal["missing_required_fields"], [])
        self.assertFalse(proposal["requires_human_review"])
        self.assertFalse(proposal["applied"])
        self.assertFalse(proposal["values_modified"])
        for mapping in proposal["mappings"]:
            self.assertEqual(mapping["status"], "proposed")
            self.assertGreaterEqual(mapping["confidence"], ingestion.AUTO_MAP_CONFIDENCE)
            self.assertFalse(mapping["requires_human_review"])
        self.assertEqual(
            [m["target_field"] for m in proposal["mappings"]], RUNWAY_HEADERS,
        )
        # Common real-world units variant is still a high-confidence header match.
        variant = ingestion.propose_column_mappings(
            ["Site ID", "Measured At (UTC)", "Tank Capacity (L)", "Fuel Level (L)", "Burn LPH", "Reserve (L)"]
        )
        self.assertEqual(variant["destination"], "runway")
        self.assertEqual(variant["mappings"][3]["target_field"], "fuel_level_l")

    def test_fleet_and_corridor_headers_route_to_their_sides(self):
        fleet = ingestion.propose_column_mappings([
            "fleet_id", "vehicle_id", "vehicle_type", "fleet_status", "fuel_type",
            "odometer_km", "last_seen_at",
        ])
        self.assertEqual(fleet["destination"], "fleet")
        self.assertEqual(fleet["ambiguous_columns"], [])
        self.assertEqual(fleet["unmapped_columns"], [])
        self.assertEqual(fleet["missing_required_fields"], [])
        self.assertFalse(fleet["requires_human_review"])
        self.assertEqual(
            {m["target_field"] for m in fleet["mappings"]},
            {"fleet_id", "vehicle_id", "vehicle_type", "fleet_status", "fleet_fuel_type", "odometer_km", "last_seen_at"},
        )
        corridor = ingestion.propose_column_mappings([
            "corridor_id", "corridor_name", "segment_id", "road_status", "risk_level", "effective_at",
        ])
        self.assertEqual(corridor["destination"], "corridor")
        self.assertEqual(corridor["ambiguous_columns"], [])
        self.assertEqual(corridor["unmapped_columns"], [])
        self.assertEqual(corridor["missing_required_fields"], [])
        self.assertFalse(corridor["requires_human_review"])

    def test_ambiguous_headers_never_pick_a_target_and_are_flagged(self):
        headers = ["id", "status", "name", "latitude", "date"]
        proposal = ingestion.propose_column_mappings(headers)
        self.assertEqual(proposal["ambiguous_columns"], headers)
        self.assertIsNone(proposal["destination"])
        self.assertTrue(proposal["requires_human_review"])
        self.assertFalse(proposal["applied"])
        self.assertFalse(proposal["values_modified"])
        for mapping in proposal["mappings"]:
            self.assertEqual(mapping["status"], "ambiguous")
            self.assertIsNone(mapping["target_field"])
            self.assertIsNone(mapping["target_group"])
            self.assertIsNone(mapping["destination"])
            self.assertTrue(mapping["requires_human_review"])
            self.assertGreaterEqual(len(mapping["candidates"]), 2)
            self.assertGreaterEqual(mapping["confidence"], ingestion.AUTO_MAP_CONFIDENCE)

    def test_unmapped_low_confidence_and_missing_required_fields_flagged(self):
        proposal = ingestion.propose_column_mappings(["site_id", "Measured At (UTC)", "Fuel Level (L) Extra", "Notes"])
        statuses = {m["source_column"]: m["status"] for m in proposal["mappings"]}
        self.assertEqual(statuses["Notes"], "unmapped")
        self.assertEqual(statuses["Fuel Level (L) Extra"], "low_confidence")
        self.assertIn("Notes", proposal["unmapped_columns"])
        self.assertIn("Fuel Level (L) Extra", proposal["low_confidence_columns"])
        self.assertTrue(proposal["requires_human_review"])
        self.assertIn("tank_capacity_l", proposal["missing_required_fields"])
        self.assertIn("reserve_l", proposal["missing_required_fields"])
        self.assertTrue(any("missing required destination fields" in reason for reason in proposal["review_reasons"]))
        # Low confidence is only a proposal, never auto-applied or value-filled.
        low = next(m for m in proposal["mappings"] if m["source_column"] == "Fuel Level (L) Extra")
        self.assertEqual(low["target_field"], "fuel_level_l")
        self.assertFalse(proposal["applied"])
        self.assertNotIn("rows", proposal)

    def test_duplicate_target_columns_are_ambiguous_conflict_not_last_wins(self):
        headers = ["site_id", "site_code", "measured_at", "tank_capacity_l", "fuel_level_l", "burn_lph", "reserve_l"]
        proposal = ingestion.propose_column_mappings(headers)
        self.assertEqual(proposal["ambiguous_columns"], ["site_id", "site_code"])
        self.assertTrue(proposal["requires_human_review"])
        for mapping in proposal["mappings"][:2]:
            self.assertEqual(mapping["status"], "ambiguous")
            self.assertIsNone(mapping["target_field"])
            self.assertIn("same target field", mapping["reason"])
        self.assertIn("site_id", proposal["missing_required_fields"])

    def test_mixed_destinations_are_flagged_without_silent_routing(self):
        proposal = ingestion.propose_column_mappings(["site_id", "fuel_level_l", "fleet_id", "vehicle_id"])
        self.assertIsNone(proposal["destination"])
        self.assertTrue(proposal["destination_conflict"])
        self.assertTrue(proposal["requires_human_review"])
        self.assertTrue(any("multiple destinations" in reason for reason in proposal["review_reasons"]))

    def test_empty_headers_and_duplicate_columns_require_review(self):
        empty = ingestion.propose_column_mappings([])
        self.assertTrue(empty["requires_human_review"])
        self.assertEqual(empty["mappings"], [])
        self.assertIsNone(empty["destination"])
        duplicate = ingestion.propose_column_mappings(["site_id", "site_id"])
        self.assertEqual(duplicate["ambiguous_columns"], ["site_id", "site_id"])
        self.assertTrue(duplicate["requires_human_review"])

    def test_existing_pilot_fuel_template_headers_map_cleanly_to_runway(self):
        from corridor_lifeline.fuel_ingestion import TEMPLATE_HEADER
        proposal = ingestion.propose_column_mappings(TEMPLATE_HEADER)
        self.assertEqual(proposal["destination"], "runway")
        self.assertEqual(proposal["missing_required_fields"], [])
        self.assertEqual(proposal["ambiguous_columns"], [])
        self.assertEqual(proposal["unmapped_columns"], [])
        self.assertFalse(proposal["requires_human_review"])

    def test_classifier_metadata_has_no_values_and_no_side_effects(self):
        proposal = ingestion.propose_column_mappings(RUNWAY_HEADERS)
        serialized = json.dumps(proposal)
        self.assertNotIn("site-a", serialized)
        self.assertNotIn("185000", serialized)
        self.assertEqual(proposal["applied"], False)
        self.assertEqual(proposal["values_modified"], False)
        self.assertIn("Mapping proposals only", proposal["note"])


class ServiceTests(unittest.TestCase):
    def test_service_extracts_preserves_blanks_and_does_not_invent_values(self):
        raw = (
            "site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l\n"
            "site-a,2026-12-21T06:00:00+08:00,500000,,4200,\n"
        ).encode("utf-8")
        service = ingestion.DocumentIngestionService()
        result = service.ingest("tenant-a", "readings.csv", raw, actor="synthetic-user")
        self.assertTrue(result["ok"])
        self.assertEqual(result["tenant_id"], "tenant-a")
        self.assertEqual(result["classification"]["destination"], "runway")
        self.assertFalse(result["applied"])
        table = result["extraction"]["tables"][0]
        self.assertEqual(table["rows"], [["site-a", "2026-12-21T06:00:00+08:00", "500000", "", "4200", ""]])
        self.assertEqual(result["classification"]["proposals"][0]["note"].split(" ", 1)[0], "Mapping")
        self.assertEqual(service.count_uploads("tenant-a"), 1)

    def test_service_structured_errors_for_blocked_unsupported_and_invalid_uploads(self):
        service = ingestion.DocumentIngestionService()
        cases = [
            ("tool.exe", b"MZ\x90\x00", "executable_not_allowed"),
            ("archive.zip", b"PK\x03\x04", "archive_not_allowed"),
            ("plain.pdf", PDF_BYTES, "unsupported_document_type"),
            ("bad.csv", b"site_id,notes\nsite-a\x00bad\n", "invalid_document"),
            ("bad.csv", b"site_id,notes\nsite-a,one,extra\n", "invalid_document"),
        ]
        for filename, data, expected in cases:
            with self.subTest(filename=filename, expected=expected):
                result = service.ingest("tenant-a", filename, data)
                self.assertFalse(result["ok"])
                self.assertFalse(result["stored"])
                self.assertEqual(result["error"]["code"], expected)
                self.assertNotIn("site-a", json.dumps(result["error"]))
        self.assertEqual(service.count_uploads("tenant-a"), 0)

    def test_service_tenant_isolation_for_get_list_delete_and_counts(self):
        service = ingestion.DocumentIngestionService()
        a = service.ingest("tenant-a", "a.csv", RUNWAY_CSV)
        b = service.ingest(
            "tenant-b", "b.csv",
            ("site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l\n"
             "site-b,2026-12-21T06:00:00+08:00,500000,185000,4200,50000\n").encode("utf-8"),
        )
        self.assertTrue(a["ok"] and b["ok"])
        self.assertNotEqual(a["upload_id"], b["upload_id"])
        self.assertEqual([u["upload_id"] for u in service.list_uploads("tenant-a")], [a["upload_id"]])
        self.assertEqual([u["upload_id"] for u in service.list_uploads("tenant-b")], [b["upload_id"]])
        self.assertEqual(service.count_uploads("tenant-a"), 1)
        self.assertEqual(service.count_uploads("tenant-b"), 1)
        # Foreign ids are indistinguishable from missing ids; no existence oracle.
        self.assertIsNone(service.get_upload("tenant-a", b["upload_id"]))
        self.assertIsNone(service.get_upload("tenant-a", "upl_does_not_exist"))
        self.assertIsNone(service.get_upload("tenant-b", a["upload_id"]))
        self.assertFalse(service.delete_upload("tenant-a", b["upload_id"]))
        self.assertFalse(service.delete_upload("tenant-c", a["upload_id"]))
        self.assertIsNotNone(service.get_upload("tenant-b", b["upload_id"]))
        self.assertIsNotNone(service.get_upload("tenant-a", a["upload_id"]))
        self.assertTrue(service.delete_upload("tenant-b", b["upload_id"]))
        self.assertIsNone(service.get_upload("tenant-b", b["upload_id"]))
        self.assertEqual(service.count_uploads("tenant-a"), 1)
        # Returned records are deep copies; mutating a caller copy does not alter stored tenant data.
        fetched = service.get_upload("tenant-a", a["upload_id"])
        fetched["tenant_id"] = "tenant-b"
        self.assertEqual(service.get_upload("tenant-a", a["upload_id"])["tenant_id"], "tenant-a")

    def test_service_rejects_invalid_scope_and_file_tenant_column_never_scopes(self):
        service = ingestion.DocumentIngestionService()
        raw = (
            b"tenant_id,site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l\n"
            b"tenant-b,site-a,2026-12-21T06:00:00+08:00,500000,185000,4200,50000\n"
        )
        result = service.ingest("tenant-a", "mixed.csv", raw)
        self.assertTrue(result["ok"])
        self.assertEqual(result["tenant_id"], "tenant-a")
        proposal = result["classification"]["proposals"][0]
        self.assertIn("tenant_id", proposal["ambiguous_columns"])
        self.assertNotIn("tenant_id", proposal["mapped_columns"])
        self.assertTrue(result["requires_human_review"])
        self.assertEqual([u["tenant_id"] for u in service.list_uploads("tenant-a")], ["tenant-a"])
        self.assertEqual(service.list_uploads("tenant-b"), [])
        for bad_tenant in (None, "", "   ", "tenant a", "tenant\nb", 123):
            with self.subTest(tenant=bad_tenant):
                with self.assertRaises(ingestion.TenantScopeError):
                    service.ingest(bad_tenant, "a.csv", RUNWAY_CSV)
        with self.assertRaises(ingestion.TenantScopeError):
            service.ingest("tenant-a", "a.csv", RUNWAY_CSV, actor="bad\nactor")

    def test_service_quota_is_per_tenant(self):
        service = ingestion.DocumentIngestionService(max_uploads_per_tenant=1)
        first = service.ingest("tenant-a", "a.csv", RUNWAY_CSV)
        self.assertTrue(first["ok"])
        second = service.ingest("tenant-a", "a2.csv", RUNWAY_CSV)
        self.assertFalse(second["ok"])
        self.assertEqual(second["error"]["code"], "tenant_quota_exceeded")
        self.assertEqual(service.count_uploads("tenant-a"), 1)
        other = service.ingest("tenant-b", "b.csv", RUNWAY_CSV)
        self.assertTrue(other["ok"])
        self.assertEqual(service.count_uploads("tenant-b"), 1)

    def test_service_docx_text_only_and_multitable_results_require_review(self):
        service = ingestion.DocumentIngestionService()
        text_only = service.ingest(
            "tenant-a", "note.docx",
            make_docx('<w:p><w:r><w:t>No table in this document.</w:t></w:r></w:p>'),
        )
        self.assertTrue(text_only["ok"])
        self.assertEqual(text_only["extraction"]["tables"], [])
        self.assertEqual(text_only["classification"]["destination"], None)
        self.assertTrue(text_only["requires_human_review"])
        self.assertFalse(text_only["applied"])
        two_tables = make_docx(
            '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>fleet_id</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t>vehicle_id</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
            '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>corridor_id</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t>corridor_name</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
        )
        mixed = service.ingest("tenant-a", "mixed.docx", two_tables)
        self.assertTrue(mixed["ok"])
        self.assertIsNone(mixed["classification"]["destination"])
        self.assertTrue(mixed["classification"]["destination_conflict"])
        self.assertTrue(mixed["requires_human_review"])

    def test_module_imports_are_stdlib_only(self):
        tree = ast.parse(Path(ingestion.__file__).read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        allowed = set(getattr(sys, "stdlib_module_names", ())) | {"__future__"}
        self.assertTrue(imported <= allowed, imported - allowed)


if __name__ == "__main__":
    unittest.main()

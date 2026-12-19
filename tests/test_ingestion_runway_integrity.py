"""A13 backend data integrity tests: ingestion, runway, persistence, export, audit.

Synthetic local data only; no auth/CLI/UI changes are exercised here.
"""
import csv
import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from corridor_lifeline import fuel_ingestion, pilot_data
from corridor_lifeline.fuel_ingestion import (
    TEMPLATE_HEADER, audit_record, export_csv, parse_csv, runway, validate_reading,
)
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_data import PilotStore, observation_cutoff, utc_instant

HEADER = ",".join(TEMPLATE_HEADER)
BASE = {
    "site_id": "site-a",
    "measured_at": "2026-12-18T06:00:00+08:00",
    "tank_capacity_l": "500000",
    "fuel_level_l": "185000",
    "burn_lph": "4200",
    "reserve_l": "50000",
}
DELIVERY = {
    "next_delivery_at": "2026-12-19T14:00:00+08:00",
    "next_delivery_l": "120000",
    "delivery_confirmed": "yes",
}
TENANT = "ten_synthetic_a13"
ACTOR = "operator@example.invalid"


def csv_row(**overrides):
    values = {**BASE, **overrides}
    return ",".join(str(values.get(name, "")) for name in TEMPLATE_HEADER)


def validated(**overrides):
    reading, errors = validate_reading({**BASE, **overrides})
    if errors:
        raise AssertionError(errors)
    return reading


class RunwayEdgeCaseTests(unittest.TestCase):
    def test_zero_and_negative_burn_return_explicit_unknown(self):
        for burn in (0, -1, -4200):
            with self.subTest(burn=burn):
                result = runway({**validated(), "burn_lph": burn})
                self.assertTrue(result["unknown"])
                self.assertIsNone(result["hours_to_reserve"])
                self.assertIsNone(result["hours_to_empty"])
                self.assertIsNone(result["already_below_reserve"])
                json.dumps(result, allow_nan=False)

    def test_missing_and_invalid_inputs_return_explicit_unknown(self):
        cases = [
            None,
            [],
            {},
            {"fuel_level_l": 185000, "burn_lph": 4200, "reserve_l": 50000},
            {**validated(), "measured_at": ""},
            {**validated(), "measured_at": "2026-12-18T06:00:00"},
            {**validated(), "fuel_level_l": "185000"},
            {**validated(), "fuel_level_l": True},
            {**validated(), "burn_lph": float("nan")},
            {**validated(), "fuel_level_l": 600000},
            {**validated(), "reserve_l": 500000},
            {**validated(), **DELIVERY, "tank_capacity_l": None},
            {**validated(), **DELIVERY, "next_delivery_at": "not-a-date"},
            {**validated(), **DELIVERY, "next_delivery_at": "2026-12-17T06:00:00+08:00"},
            {**validated(), **DELIVERY, "next_delivery_l": -1},
            {**validated(), "delivery_confirmed": "maybe"},
        ]
        for reading in cases:
            with self.subTest(reading=reading):
                result = runway(reading)
                self.assertTrue(result.get("unknown"), result)
                self.assertIsNone(result["hours_to_reserve"])
                self.assertIsNone(result["hours_to_empty"])
                self.assertIsNone(result["already_below_reserve"])

    def test_valid_runway_and_confirmed_delivery_capacity_cap(self):
        reading = validated()
        result = runway(reading)
        self.assertNotIn("unknown", result)
        self.assertEqual(result["hours_to_reserve"], 32.14)
        self.assertEqual(result["hours_to_empty"], 44.05)
        self.assertFalse(result["already_below_reserve"])
        self.assertFalse(result["assumptions"]["confirmed_delivery_counted"])

        delivered = runway(validated(
            next_delivery_at="2026-12-18T16:00:00+08:00",
            next_delivery_l="1000000", delivery_confirmed="yes"))
        # Delivery at +10 h leaves 143,000 L; a 1,000,000 L delivery caps at 500,000 L.
        self.assertTrue(delivered["assumptions"]["confirmed_delivery_counted"])
        self.assertEqual(delivered["hours_to_reserve_with_confirmed_delivery"], 117.14)

    def test_reserve_threshold_boundaries_and_delivery_at_breach(self):
        at_reserve = runway(validated(
            fuel_level_l="50000", next_delivery_at="2026-12-18T16:00:00+08:00",
            next_delivery_l="100000", delivery_confirmed="yes"))
        self.assertTrue(at_reserve["already_below_reserve"])
        self.assertEqual(at_reserve["hours_to_reserve"], 0.0)
        self.assertEqual(at_reserve["hours_to_empty"], round(50000 / 4200, 2))
        self.assertNotIn("hours_to_reserve_with_confirmed_delivery", at_reserve)
        self.assertFalse(at_reserve["assumptions"]["confirmed_delivery_counted"])

        below = runway(validated(fuel_level_l="49999"))
        self.assertTrue(below["already_below_reserve"])
        self.assertEqual(below["hours_to_reserve"], 0.0)

        empty = runway(validated(fuel_level_l="0", reserve_l="0"))
        self.assertTrue(empty["already_below_reserve"])
        self.assertEqual(empty["hours_to_reserve"], 0.0)
        self.assertEqual(empty["hours_to_empty"], 0.0)

        # 140,000 - 50,000 = 90,000 L at 3,000 L/h reaches reserve exactly at +30 h.
        breach = runway(validated(
            fuel_level_l="140000", burn_lph="3000",
            next_delivery_at="2026-12-19T12:00:00+08:00",
            next_delivery_l="100000", delivery_confirmed="yes"))
        self.assertEqual(breach["hours_to_reserve"], 30.0)
        self.assertNotIn("hours_to_reserve_with_confirmed_delivery", breach)
        self.assertFalse(breach["assumptions"]["confirmed_delivery_counted"])

        just_above = runway(validated(fuel_level_l="51000"))
        self.assertFalse(just_above["already_below_reserve"])
        self.assertGreater(just_above["hours_to_reserve"], 0.0)

    def test_string_delivery_flag_no_is_not_counted(self):
        reading = validated()
        result = runway({**reading, "next_delivery_at": "2026-12-18T16:00:00+08:00",
                         "next_delivery_l": 120000, "delivery_confirmed": "no"})
        self.assertNotIn("hours_to_reserve_with_confirmed_delivery", result)
        self.assertFalse(result["assumptions"]["confirmed_delivery_counted"])


class ValidationAndCsvTests(unittest.TestCase):
    def test_zero_negative_burn_and_missing_fields_rejected(self):
        for overrides, field in (({"burn_lph": "0"}, "burn_lph"),
                                 ({"burn_lph": "-1"}, "burn_lph"),
                                 ({"tank_capacity_l": ""}, "tank_capacity_l"),
                                 ({"fuel_level_l": ""}, "fuel_level_l"),
                                 ({"reserve_l": ""}, "reserve_l"),
                                 ({"site_id": ""}, "site_id")):
            with self.subTest(overrides=overrides):
                reading, errors = validate_reading({**BASE, **overrides})
                self.assertIsNone(reading)
                self.assertTrue(any(field in error for error in errors), errors)

    def test_ambiguous_number_underscores_are_rejected(self):
        for field, value in (("fuel_level_l", "1_000"), ("burn_lph", "4_200"),
                             ("tank_capacity_l", "500_000"), ("reserve_l", "50_000")):
            with self.subTest(field=field):
                reading, errors = validate_reading({**BASE, field: value})
                self.assertIsNone(reading)
                self.assertTrue(any("must be a number" in error for error in errors))
        reading, errors = validate_reading({**BASE, "fuel_level_l": "185,000"})
        self.assertEqual(errors, [])
        self.assertEqual(reading["fuel_level_l"], 185000.0)

    def test_timezone_equivalence_and_delivery_order(self):
        utc_form, errors = validate_reading({
            **BASE, "measured_at": "2026-12-18T06:00:00+08:00",
            "next_delivery_at": "2026-12-17T22:00:00Z", "next_delivery_l": "120000",
            "delivery_confirmed": "yes"})
        self.assertEqual(errors, [])
        self.assertEqual(utc_form["next_delivery_at"], "2026-12-17T22:00:00+00:00")
        # Delivery at the exact same instant as measurement is allowed; one second before is not.
        same_tick, errors = validate_reading({
            **BASE, "measured_at": "2026-12-18T06:00:00+08:00",
            "next_delivery_at": "2026-12-18T06:00:00+08:00", "next_delivery_l": "1",
            "delivery_confirmed": "yes"})
        self.assertEqual(errors, [])
        self.assertTrue(same_tick["runway"]["assumptions"]["confirmed_delivery_counted"])
        before, errors = validate_reading({
            **BASE, "measured_at": "2026-12-18T06:00:00+08:00",
            "next_delivery_at": "2026-12-17T21:59:59+00:00", "next_delivery_l": "1",
            "delivery_confirmed": "yes"})
        self.assertIsNone(before)
        self.assertTrue(any("before measured_at" in error for error in errors))

    def test_csv_duplicate_across_timezones_and_distinct_sites(self):
        same_instant = "2026-12-17T22:00:00Z"
        doc = "\n".join([HEADER, csv_row(), csv_row(measured_at=same_instant),
                         csv_row(site_id="site-b"), csv_row()]) + "\n"
        readings, errors = parse_csv(doc)
        self.assertEqual(len(readings), 2)
        self.assertEqual({r["site_id"] for r in readings}, {"site-a", "site-b"})
        self.assertEqual(len(errors), 2)
        self.assertEqual(errors[0]["row"], 3)
        self.assertIn("duplicate", errors[0]["errors"][0])
        self.assertEqual(errors[1]["row"], 5)

    def test_row_limit_counts_records_not_physical_lines(self):
        blank_heavy = HEADER + "\n" + "\n" * 600 + csv_row() + "\n"
        readings, errors = parse_csv(blank_heavy)
        self.assertEqual(len(readings), 1)
        self.assertEqual(errors, [])

        body = []
        for index in range(500):
            body.append("")
            body.append(csv_row(site_id=f"site-{index}"))
        readings, errors = parse_csv(HEADER + "\n" + "\n".join(body) + "\n")
        self.assertEqual(len(readings), 500)
        self.assertEqual(errors, [])

        body.append("")
        body.append(csv_row(site_id="site-500"))
        readings, errors = parse_csv(HEADER + "\n" + "\n".join(body) + "\n")
        self.assertEqual(len(readings), 500)
        self.assertEqual(len(errors), 1)
        self.assertIn("more than 500", errors[0]["errors"][0])

        quoted = '"site\nx",2026-12-18T06:00:00+08:00,500000,185000,4200,50000,,,\n'
        readings, errors = parse_csv(HEADER + "\n" + quoted * 300)
        self.assertEqual(readings, [])
        self.assertEqual(len(errors), 300)
        self.assertFalse(any("more than 500" in error for err in errors
                             for error in err["errors"]))

    def test_header_only_and_blank_data_csv_are_rejected(self):
        for text in (HEADER + "\n", HEADER + "\n\n   \n"):
            readings, errors = parse_csv(text)
            self.assertEqual(readings, [])
            self.assertEqual(len(errors), 1)
            self.assertEqual(errors[0]["row"], 1)
            self.assertIn("no data rows", errors[0]["errors"][0])

    def test_csv_row_numbers_skip_blank_lines_but_keep_physical_start(self):
        doc = HEADER + "\n\n" + csv_row() + "\n" + csv_row(site_id="x" * 129) + "\n"
        readings, errors = parse_csv(doc)
        self.assertEqual(len(readings), 1)
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["row"], 4)
        self.assertTrue(any("site_id" in error for error in errors[0]["errors"]))


class ExportAndAuditTests(unittest.TestCase):
    def test_export_roundtrip_preserves_all_template_fields(self):
        first = validated(**DELIVERY)
        second = validated(site_id="site-b", fuel_level_l="90000",
                           measured_at="2026-12-18T07:00:00+08:00")
        raw = export_csv([first, second])
        parsed, errors = parse_csv(raw)
        self.assertEqual(errors, [])
        self.assertEqual(len(parsed), 2)
        for original, again in zip((first, second), parsed):
            for field in TEMPLATE_HEADER:
                self.assertEqual(again[field], original[field], field)
        rows = list(csv.DictReader(io.StringIO(raw)))
        self.assertEqual(rows[0]["delivery_confirmed"], "yes")
        self.assertEqual(rows[1]["delivery_confirmed"], "no")

    def test_export_treats_string_no_as_unconfirmed(self):
        reading = validated()
        reading["delivery_confirmed"] = "no"
        rows = list(csv.DictReader(io.StringIO(export_csv([reading]))))
        self.assertEqual(rows[0]["delivery_confirmed"], "no")

    def test_export_neutralises_formula_prefixes_in_text_cells(self):
        reading = validated(**DELIVERY)
        reading["site_id"] = "=1+1"
        reading["measured_at"] = "+cmd"
        reading["next_delivery_at"] = "@SUM(1)"
        rows = list(csv.DictReader(io.StringIO(export_csv([reading]))))
        self.assertEqual(rows[0]["site_id"], "'=1+1")
        self.assertEqual(rows[0]["measured_at"], "'+cmd")
        self.assertEqual(rows[0]["next_delivery_at"], "'@SUM(1)")

    def test_export_neutralises_unicode_prefixed_formula_payloads_every_text_cell(self):
        payloads = [
            "\ufeff=1+1",
            "\u200b=1+1",
            "\u200c+cmd",
            "\u200d-cmd",
            "\u2060@SUM(1)",
            "\u00ad=1+1",
            "\u200e=1+1",
            "\u2028@SUM(1)",
            "\ufeff \u200b\t@SUM(A1:A2)",
            "\u00a0\u2003=1+1",
            "\x00\x01\x1f=1+1",
        ]
        fields = ("site_id", "measured_at", "tank_capacity_l", "fuel_level_l",
                  "burn_lph", "reserve_l", "next_delivery_at", "next_delivery_l")
        for field in fields:
            for payload in payloads:
                with self.subTest(field=field, payload=repr(payload)):
                    reading = validated(**DELIVERY)
                    reading[field] = payload
                    rows = list(csv.DictReader(io.StringIO(export_csv([reading]))))
                    self.assertEqual(rows[0][field], "'" + payload)

    def test_export_preserves_legitimate_and_non_formula_prefixed_values(self):
        for site_id in ("site-a", "paddock 1!", "Münster-1", "O'Brien", "site+1",
                        "\ufeffsite-a", "\u200bsite-a"):
            with self.subTest(site_id=repr(site_id)):
                reading, errors = validate_reading(
                    {**BASE, **DELIVERY, "site_id": site_id})
                self.assertEqual(errors, [])
                raw = export_csv([reading])
                rows = list(csv.DictReader(io.StringIO(raw)))
                self.assertEqual(rows[0]["site_id"], site_id)
                parsed, parse_errors = parse_csv(raw)
                self.assertEqual(parse_errors, [])
                self.assertEqual(parsed[0]["site_id"], site_id)

    def test_audit_record_snapshot_hash_and_validation(self):
        reading = validated(**DELIVERY)
        instant = datetime(2026, 12, 19, 0, 0, tzinfo=timezone.utc)
        record = audit_record(reading, actor="user-1", source="manual", now=instant)
        self.assertEqual(record["actor"], "user-1")
        self.assertEqual(record["source"], "manual")
        self.assertEqual(record["reading"]["site_id"], "site-a")
        self.assertEqual(set(record["reading"]), set(TEMPLATE_HEADER))
        expected = hashlib.sha256(json.dumps(
            record["reading"], sort_keys=True, allow_nan=False).encode()).hexdigest()
        self.assertEqual(record["reading_sha256"], expected)
        changed = audit_record({**reading, "next_delivery_l": 1}, actor="user-1",
                               source="manual", now=instant)
        self.assertNotEqual(changed["reading_sha256"], record["reading_sha256"])
        for kwargs in ({"actor": "   ", "source": "manual"},
                       {"actor": "user-1", "source": "telepathy"},
                       {"actor": "user-1", "source": "csv", "now": datetime(2026, 12, 19)}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                audit_record(reading, **kwargs)
        offset = audit_record(reading, actor="user-1", source="csv",
                              now=datetime(2026, 12, 19, 8, 0, tzinfo=timezone(timedelta(hours=8))))
        self.assertTrue(offset["imported_at"].endswith("+00:00"))
        self.assertTrue(offset["imported_at"].startswith("2026-12-19T00:00:00"))


class PilotStoreIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = PilotStore(Path(self.tmp.name) / "pilot.sqlite3")
        self.addCleanup(self.store.close)

    def insert(self, readings, *, source="manual"):
        return self.store.insert_readings(TENANT, readings, actor=ACTOR, source=source)

    def test_out_of_order_mixed_timezones_select_and_export_by_utc(self):
        older = validated(site_id="site-a", measured_at="2026-12-18T10:00:00+08:00",
                          fuel_level_l="150000")
        newer = validated(site_id="site-a", measured_at="2026-12-18T05:00:00+00:00",
                          fuel_level_l="200000")
        stored_older = self.insert([older])[0]["reading"]
        stored_newer = self.insert([newer])[0]["reading"]
        latest = self.store.latest_reading(TENANT, "site-a")
        self.assertEqual(latest["id"], stored_newer["id"])
        self.assertEqual(latest["fuel_level_l"], 200000.0)
        items = self.store.list_readings(TENANT, "site-a")
        self.assertEqual([item["id"] for item in items],
                         [stored_newer["id"], stored_older["id"]])
        exported = self.store.export_readings(TENANT, "site-a")
        self.assertEqual([item["id"] for item in exported],
                         [stored_older["id"], stored_newer["id"]])
        site = self.store.list_sites(TENANT)[0]
        self.assertEqual(site["site_id"], "site-a")
        self.assertEqual(site["reading_count"], 2)
        self.assertEqual(site["latest_measured_at"], newer["measured_at"])

    def test_future_readings_never_become_latest_or_invent_runway(self):
        future_only = validated(site_id="future-only",
                                measured_at="2099-01-01T00:00:00+00:00")
        self.insert([future_only])
        self.assertIsNone(self.store.latest_reading(TENANT, "future-only"))
        site = self.store.list_sites(TENANT)[0]
        self.assertEqual(site["site_id"], "future-only")
        self.assertIsNone(site["latest_measured_at"])
        # Historical export/list availability is preserved without treating it as current.
        self.assertEqual(len(self.store.export_readings(TENANT, "future-only")), 1)

        older = validated(site_id="mixed",
                          measured_at="2026-12-18T00:00:00+00:00")
        future = validated(site_id="mixed", measured_at="2099-01-01T00:00:00+00:00")
        stored_older = self.insert([older])[0]["reading"]
        self.insert([future])
        self.assertEqual(self.store.latest_reading(TENANT, "mixed")["id"], stored_older["id"])

    def test_duplicate_instant_across_uploads_has_deterministic_tiebreak(self):
        first = validated(site_id="site-a", measured_at="2026-12-18T06:00:00+08:00",
                          fuel_level_l="150000")
        second = validated(site_id="site-a", measured_at="2026-12-17T22:00:00+00:00",
                           fuel_level_l="160000")
        self.insert([first])
        self.insert([second])
        latest = self.store.latest_reading(TENANT, "site-a")
        self.assertEqual(latest["fuel_level_l"], 160000.0)
        self.assertEqual(len(self.store.list_readings(TENANT, "site-a")), 2)
        self.assertEqual(len(self.store.list_audit(TENANT)), 2)

    def test_insert_readings_writes_complete_audit_rows_atomically(self):
        first = validated(site_id="site-a")
        second = validated(site_id="site-b", measured_at="2026-12-18T07:00:00+08:00")
        stored = self.insert([first, second], source="csv_import")
        self.assertEqual(len(stored), 2)
        self.assertEqual({item["reading"]["source"] for item in stored}, {"csv_import"})
        self.assertEqual(len({item["reading"]["imported_at"] for item in stored}), 1)
        audit_rows = self.store.list_audit(TENANT)
        self.assertEqual(len(audit_rows), 2)
        self.assertEqual([row["action"] for row in audit_rows],
                         ["reading_csv_import", "reading_csv_import"])
        for row, item in zip(reversed(audit_rows), stored):
            self.assertEqual(row["tenant_id"], TENANT)
            self.assertEqual(row["actor"], ACTOR)
            self.assertEqual(row["entity_id"], item["reading"]["id"])
            detail = row["detail"]
            self.assertEqual(detail["source"], "csv")
            self.assertEqual(detail["actor"], ACTOR)
            self.assertEqual(detail["reading_id"], item["reading"]["id"])
            self.assertEqual(set(detail["reading"]), set(TEMPLATE_HEADER))
            expected = hashlib.sha256(json.dumps(
                detail["reading"], sort_keys=True, allow_nan=False).encode()).hexdigest()
            self.assertEqual(detail["reading_sha256"], expected)
            self.assertEqual(detail["imported_at"], row["at"])
            self.assertEqual(detail["imported_at"], item["reading"]["imported_at"])

    def test_empty_import_rejected_and_audit_failure_rolls_back_batch(self):
        with self.assertRaises(ValueError):
            self.insert([])
        self.assertEqual(self.store.list_audit(TENANT), [])

        with self.store._lock:
            self.store._db.executescript(
                "CREATE TRIGGER synthetic_bad_site BEFORE INSERT ON pilot_audit "
                "WHEN NEW.detail LIKE '%bad-site%' BEGIN "
                "SELECT RAISE(ABORT, 'synthetic audit failure'); END;")
        good = validated(site_id="good-site")
        bad = validated(site_id="bad-site", measured_at="2026-12-18T07:00:00+08:00")
        with self.assertRaises(sqlite3.DatabaseError):
            self.insert([good, bad], source="csv_import")
        self.assertEqual(self.store.list_readings(TENANT), [])
        self.assertEqual(self.store.list_audit(TENANT), [])
        self.assertEqual(self.store.list_sites(TENANT), [])
        with self.store._lock:
            self.store._db.executescript("DROP TRIGGER synthetic_bad_site;")
        stored = self.insert([good])
        self.assertEqual(len(stored), 1)
        self.assertEqual(len(self.store.list_audit(TENANT)), 1)

    def test_add_audit_failure_rolls_back_and_connection_stays_usable(self):
        with self.store._lock:
            self.store._db.executescript(
                "CREATE TRIGGER synthetic_audit_failure BEFORE INSERT ON pilot_audit "
                "BEGIN SELECT RAISE(ABORT, 'synthetic audit failure'); END;")
        with self.assertRaises(sqlite3.DatabaseError):
            self.store.add_audit(TENANT, ACTOR, "data_export", detail={"row_count": 1})
        self.assertEqual(self.store.list_audit(TENANT), [])
        with self.store._lock:
            self.store._db.executescript("DROP TRIGGER synthetic_audit_failure;")
        entry = self.store.add_audit(TENANT, ACTOR, "data_export", detail={"row_count": 1})
        self.assertEqual(entry["action"], "data_export")
        self.assertEqual(len(self.store.list_audit(TENANT)), 1)

    def test_observation_cutoff_and_stamps_keep_microsecond_width(self):
        fixed = datetime(2026, 12, 19, 0, 0, tzinfo=timezone.utc)
        with patch.object(pilot_data, "datetime") as fake_datetime:
            fake_datetime.now.return_value = fixed
            self.assertEqual(observation_cutoff(), "2026-12-19T00:05:00.000000+00:00")
        self.assertEqual(pilot_data._stamp(fixed), "2026-12-19T00:00:00.000000+00:00")
        self.assertEqual(utc_instant("2026-12-19T08:00:00+08:00"),
                         "2026-12-19T00:00:00.000000+00:00")
        self.assertIsNone(utc_instant("2026-12-19T08:00:00"))


class PilotServiceDataBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(self.tmp.name, "", auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.tenant = self.service.auth.create_tenant("Synthetic A13 Operator")
        self.user_id = self.service.auth.create_user(
            self.tenant, "operator@example.invalid", "synthetic-pass-123", "member")
        self.principal = {"tenant_id": self.tenant, "user_id": self.user_id,
                           "email": "operator@example.invalid", "role": "member"}

    def test_header_only_csv_is_atomic_422_and_blank_lines_are_not_row_limit(self):
        result, status = self.service.pilot_import_csv(
            self.principal, HEADER + "\n\n")
        self.assertEqual(status, 422)
        self.assertEqual(result["imported"], 0)
        self.assertEqual(result["row_errors"][0]["row"], 1)
        self.assertEqual(self.service.pilot_store.list_readings(self.tenant), [])
        # A27 P2-8: rejected CSV import is audited with bounded non-sensitive detail.
        audit = self.service.pilot_store.list_audit(self.tenant)
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]["action"], "csv_import_rejected")
        self.assertIsNone(audit[0]["entity_id"])
        self.assertEqual(audit[0]["detail"]["reason"], "row_errors")
        self.assertLessEqual(set(audit[0]["detail"]), {"reason", "count"})
        self.assertNotIn(HEADER, json.dumps(audit))

        text = HEADER + "\n" + "\n" * 600 + csv_row() + "\n"
        result, status = self.service.pilot_import_csv(self.principal, text)
        self.assertEqual(status, 201)
        self.assertEqual(result["imported"], 1)
        self.assertEqual(result["row_errors"], [])
        self.assertEqual(len(self.service.pilot_store.list_readings(self.tenant)), 1)

    def test_missing_future_stale_and_corrupt_readings_never_invent_a_number(self):
        result, status = self.service.pilot_runway(self.principal, "never-seen")
        self.assertEqual(status, 404)

        future = validated(site_id="future-only",
                           measured_at="2099-01-01T00:00:00+00:00")
        self.service.pilot_store.insert_readings(
            self.tenant, [future], actor=ACTOR, source="manual")
        result, status = self.service.pilot_runway(self.principal, "future-only")
        self.assertEqual(status, 404)

        old = validated(site_id="stale-site",
                        measured_at="2020-01-01T00:00:00+00:00")
        self.service.pilot_store.insert_readings(
            self.tenant, [old], actor=ACTOR, source="manual")
        result, status = self.service.pilot_runway(self.principal, "stale-site")
        self.assertEqual(status, 200)
        self.assertTrue(result["stale"])
        self.assertNotIn("unknown", result["runway"])
        self.assertEqual(result["runway"]["hours_to_reserve"], 32.14)

        with self.service.pilot_store._lock:
            self.service.pilot_store._db.execute(
                "INSERT INTO pilot_readings VALUES (?,?,?,?,?,?,?,?)",
                ("rd_corrupt", self.tenant, "corrupt-site",
                 "2026-12-18T06:00:00+08:00", "2026-12-18T06:00:00+08:00",
                 ACTOR, "manual", '{"site_id":"corrupt-site"}'))
            self.service.pilot_store._db.commit()
        result, status = self.service.pilot_runway(self.principal, "corrupt-site")
        self.assertEqual(status, 200)
        self.assertTrue(result["stale"])
        self.assertTrue(result["runway"]["unknown"])
        self.assertIsNone(result["runway"]["hours_to_reserve"])
        self.assertIsNone(result["runway"]["hours_to_empty"])


if __name__ == "__main__":
    unittest.main()

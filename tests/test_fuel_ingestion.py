import unittest
import csv
import io
from datetime import datetime, timezone

from corridor_lifeline.fuel_ingestion import (
    TEMPLATE_EXAMPLE, audit_record, export_csv, parse_csv, validate_reading,
)

GOOD = {
    "site_id": "site-a", "measured_at": "2026-12-19T06:00:00+08:00",
    "tank_capacity_l": "500000", "fuel_level_l": "185000",
    "burn_lph": "4200", "reserve_l": "50000",
    "next_delivery_at": "2026-12-20T14:00:00+08:00",
    "next_delivery_l": "120000", "delivery_confirmed": "yes",
}


class FuelIngestionTests(unittest.TestCase):
    def test_valid_reading_runway(self):
        reading, errors = validate_reading(GOOD)
        self.assertEqual(errors, [])
        # (185000-50000)/4200 = 32.14h to reserve before delivery effect
        self.assertEqual(reading["runway"]["hours_to_reserve"], 32.14)
        self.assertTrue(reading["runway"]["assumptions"]["confirmed_delivery_counted"])
        self.assertGreater(
            reading["runway"]["hours_to_reserve_with_confirmed_delivery"], 32.14)

    def test_unconfirmed_delivery_not_counted(self):
        reading, errors = validate_reading({**GOOD, "delivery_confirmed": "no"})
        self.assertEqual(errors, [])
        self.assertNotIn("hours_to_reserve_with_confirmed_delivery", reading["runway"])

    def test_rejects_level_above_capacity_and_naive_time(self):
        _, errors = validate_reading({**GOOD, "fuel_level_l": "600000",
                                      "measured_at": "2026-12-19T06:00:00"})
        self.assertTrue(any("tank_capacity_l" in e for e in errors))
        self.assertTrue(any("timezone" in e for e in errors))

    def test_rejects_zero_burn_and_bad_numbers(self):
        _, errors = validate_reading({**GOOD, "burn_lph": "0", "fuel_level_l": "lots"})
        self.assertEqual(len(errors), 2)

    def test_below_reserve_flagged(self):
        reading, _ = validate_reading({**GOOD, "fuel_level_l": "40000",
                                       "next_delivery_at": "", "next_delivery_l": ""})
        self.assertTrue(reading["runway"]["already_below_reserve"])
        self.assertEqual(reading["runway"]["hours_to_reserve"], 0.0)

    def test_csv_roundtrip_and_row_errors(self):
        readings, errors = parse_csv(TEMPLATE_EXAMPLE + "bad-row,,,,,,,,\n")
        self.assertEqual(len(readings), 1)
        self.assertEqual(errors[0]["row"], 3)
        again, errors2 = parse_csv(export_csv(readings))
        self.assertEqual(errors2, [])
        self.assertEqual(again[0]["site_id"], "example-site")

    def test_csv_missing_columns(self):
        readings, errors = parse_csv("a,b\n1,2\n")
        self.assertEqual(readings, [])
        self.assertIn("missing column", errors[0]["errors"][0])

    def test_audit_requires_actor(self):
        reading, _ = validate_reading(GOOD)
        with self.assertRaises(ValueError):
            audit_record(reading, actor="", source="csv")
        record = audit_record(reading, actor="user-1", source="csv")
        self.assertEqual(record["actor"], "user-1")

    def test_manual_types_do_not_crash(self):
        for field in GOOD:
            for value in ({}, [], True, 123, "\ud800"):
                with self.subTest(field=field, value=value):
                    reading, errors = validate_reading({**GOOD, field: value})
                    self.assertIsInstance(errors, list)

    def test_numbers_and_boolean_from_json_are_supported(self):
        reading, errors = validate_reading({**GOOD, "fuel_level_l": 185000,
                                           "delivery_confirmed": True})
        self.assertEqual(errors, [])
        self.assertEqual(reading["fuel_level_l"], 185000)

    def test_nonfinite_and_overflow_outputs_rejected(self):
        for field, value in (("fuel_level_l", "nan"), ("burn_lph", "inf"),
                             ("burn_lph", "5e-324"), ("fuel_level_l", "1,2")):
            reading, errors = validate_reading({**GOOD, field: value})
            self.assertIsNone(reading)
            self.assertTrue(errors)

    def test_huge_direct_python_integers_return_bounded_errors(self):
        huge = 10 ** 5000
        for field in ("tank_capacity_l", "fuel_level_l", "burn_lph",
                      "reserve_l", "next_delivery_l"):
            for value in (huge, -huge):
                with self.subTest(field=field, negative=value < 0):
                    reading, errors = validate_reading({**GOOD, field: value})
                    self.assertIsNone(reading)
                    self.assertTrue(any(field in error for error in errors))
                    self.assertLess(len(repr(errors)), 500)

    def test_timestamp_edge_cases_are_row_errors(self):
        for value in ("2026-12-19", "2026-12-19+08:00",
                      "0001-01-01T00:00:00+23:00", "9999-12-31T23:59:59-23:00"):
            reading, errors = validate_reading({**GOOD, "measured_at": value})
            self.assertIsNone(reading)
            self.assertTrue(errors)

    def test_site_ids_reject_formulas_controls_and_long_values(self):
        for value in ("=SUM(1)", " +cmd", "@cmd", "-cmd", "x\ty", "x" * 129):
            reading, errors = validate_reading({**GOOD, "site_id": value})
            self.assertIsNone(reading)
            self.assertTrue(errors)

    def test_export_defends_even_against_legacy_formula_site_ids(self):
        reading, _ = validate_reading(GOOD)
        reading["site_id"] = "=1+1"
        rows = list(csv.DictReader(io.StringIO(export_csv([reading]))))
        self.assertEqual(rows[0]["site_id"], "'=1+1")

    def test_duplicate_headers_and_extra_missing_fields_rejected(self):
        header, row = TEMPLATE_EXAMPLE.splitlines()
        for text in (header + ",site_id\n" + row + ",other\n",
                     header + "\n" + row + ",extra\n",
                     header + "\n" + row.rsplit(",", 1)[0] + "\n"):
            readings, errors = parse_csv(text)
            self.assertEqual(readings, [])
            self.assertTrue(errors)

    def test_csv_duplicate_instant_normalizes_timezone(self):
        header, row = TEMPLATE_EXAMPLE.splitlines()
        same = row.replace("2026-12-19T06:00:00+08:00", "2026-12-18T22:00:00Z")
        readings, errors = parse_csv(header + "\n" + row + "\n" + same + "\n")
        self.assertEqual(len(readings), 1)
        self.assertEqual(errors[0]["row"], 3)
        self.assertIn("duplicate", errors[0]["errors"][0])

    def test_csv_malformed_huge_and_unicode_errors_are_bounded(self):
        header = TEMPLATE_EXAMPLE.splitlines()[0]
        for text in (header + '\n"unterminated', header + '\n"' + "x" * 140000 + '"',
                     "x" * 1_000_001, "\ud800"):
            readings, errors = parse_csv(text)
            self.assertEqual(readings, [])
            self.assertTrue(errors)
            self.assertLess(len(repr(errors)), 500)

    def test_csv_row_limit_and_bom(self):
        readings, errors = parse_csv("\ufeff" + TEMPLATE_EXAMPLE)
        self.assertEqual(len(readings), 1)
        self.assertEqual(errors, [])
        header, row = TEMPLATE_EXAMPLE.splitlines()
        readings, errors = parse_csv(header + "\n" + "\n".join(
            row.replace("example-site", f"site-{i}") for i in range(501)))
        self.assertEqual(len(readings), 500)
        self.assertIn("more than 500", errors[-1]["errors"][0])

    def test_audit_snapshot_covers_delivery_and_capacity(self):
        reading, _ = validate_reading(GOOD)
        record = audit_record(reading, actor="user-1", source="csv",
                              now=datetime(2026, 12, 19, tzinfo=timezone.utc))
        self.assertEqual(record["reading"]["tank_capacity_l"], 500000)
        self.assertEqual(record["reading"]["next_delivery_l"], 120000)
        self.assertEqual(len(record["reading_sha256"]), 64)
        with self.assertRaises(ValueError):
            audit_record(reading, actor="user-1", source="csv", now=datetime(2026, 12, 19))


if __name__ == "__main__":
    unittest.main()

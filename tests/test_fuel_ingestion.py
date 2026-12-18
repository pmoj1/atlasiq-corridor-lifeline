import unittest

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


if __name__ == "__main__":
    unittest.main()

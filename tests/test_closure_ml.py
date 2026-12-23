import unittest
from pathlib import Path

from corridor_lifeline.closure_ml import (
    ClosureDurationPredictor, ClosureLogger, classify_cause, load_seed_csv)

SEED = Path(__file__).resolve().parent.parent / "fixtures" / \
    "corridor-closure-seed-2025-2026.csv"
REC = {"road": "Great Northern Highway", "segment": "Broome-Port Hedland",
       "cause": "Cyclone flooding", "restriction_type": "Closed",
       "source_url": "https://example.invalid/feed"}


class ClassifyTests(unittest.TestCase):
    def test_groups(self):
        self.assertEqual(classify_cause("Bushfire"), "bushfire")
        self.assertEqual(classify_cause("Ex-Cyclone Zelia flooding"),
                         "flood_cyclone")
        self.assertEqual(classify_cause("Crash"), "other")
        self.assertEqual(classify_cause(""), "other")


class PredictorTests(unittest.TestCase):
    def setUp(self):
        self.p = ClosureDurationPredictor()

    def test_flood_longer_than_fire(self):
        flood = self.p.predict("flooding")
        fire = self.p.predict("bushfire")
        self.assertGreater(flood["p50_total_days"], fire["p50_total_days"])
        self.assertGreater(flood["p80_total_days"], flood["p50_total_days"])

    def test_early_estimate_labelling(self):
        r = self.p.predict("flooding")
        self.assertFalse(r["calibrated"])
        self.assertIn("early_estimate", r["label"])
        self.assertGreater(r["sample_size"], 0)

    def test_elapsed_conditional_remaining(self):
        fresh = self.p.predict("flooding", elapsed_days=0)
        aged = self.p.predict("flooding", elapsed_days=10)
        self.assertLess(aged["p50_remaining_days"],
                        fresh["p50_remaining_days"] + 10)
        self.assertGreaterEqual(aged["p80_remaining_days"],
                                aged["p50_remaining_days"])

    def test_breach_probability_bounds_and_monotonic(self):
        short = self.p.predict("flooding", runway_hours=24)
        long = self.p.predict("flooding", runway_hours=24 * 30)
        self.assertTrue(0 <= long["breach_probability"]
                        < short["breach_probability"] <= 1)

    def test_add_completed_updates_sample(self):
        before = self.p.predict("bushfire")["sample_size"]
        self.p.add_completed("bushfire", 1.0)
        self.assertEqual(self.p.predict("bushfire")["sample_size"], before + 1)
        with self.assertRaises(ValueError):
            self.p.add_completed("bushfire", 0)


class LoggerTests(unittest.TestCase):
    def setUp(self):
        self.log = ClosureLogger()

    def test_open_update_reopen_lifecycle(self):
        r1 = self.log.ingest_snapshot("webeoc", "2026-12-20T00:00:00+00:00",
                                      [REC])
        self.assertEqual(len(r1["opened"]), 1)
        changed = {**REC, "restriction_type": "Closed, no heavy vehicles"}
        r2 = self.log.ingest_snapshot("webeoc", "2026-12-22T00:00:00+00:00",
                                      [changed])
        self.assertEqual(r2["updated"], r1["opened"])
        r3 = self.log.ingest_snapshot("webeoc", "2026-12-27T00:00:00+00:00", [])
        self.assertEqual(r3["reopened"], r1["opened"])
        row = self.log.db.execute("SELECT * FROM closure_events").fetchone()
        self.assertEqual(row["status"], "reopened")
        self.assertEqual(row["duration_days"], 7.0)
        self.assertEqual(row["first_seen_open_at"], "2026-12-27T00:00:00+00:00")

    def test_duplicate_snapshot_idempotent(self):
        self.log.ingest_snapshot("webeoc", "2026-12-20T00:00:00+00:00", [REC])
        again = self.log.ingest_snapshot(
            "webeoc", "2026-12-20T00:00:00+00:00", [REC])
        self.assertTrue(again["duplicate_snapshot"])
        n = self.log.db.execute(
            "SELECT COUNT(*) c FROM closure_events").fetchone()["c"]
        self.assertEqual(n, 1)

    def test_other_source_absence_does_not_reopen(self):
        self.log.ingest_snapshot("webeoc", "2026-12-20T00:00:00+00:00", [REC])
        r = self.log.ingest_snapshot("dfes", "2026-12-21T00:00:00+00:00", [])
        self.assertEqual(r["reopened"], [])

    def test_reopen_after_reopen_opens_new_event(self):
        self.log.ingest_snapshot("webeoc", "2026-12-20T00:00:00+00:00", [REC])
        self.log.ingest_snapshot("webeoc", "2026-12-21T00:00:00+00:00", [])
        r = self.log.ingest_snapshot("webeoc", "2026-12-25T00:00:00+00:00",
                                     [REC])
        self.assertEqual(len(r["opened"]), 1)


class AuditTests(unittest.TestCase):
    def test_prediction_scored_on_reopen_and_calibration(self):
        log = ClosureLogger()
        opened = log.ingest_snapshot(
            "webeoc", "2026-12-20T00:00:00+00:00", [REC])["opened"]
        pred = log.record_prediction(opened[0], "2026-12-20T00:00:00+00:00",
                                     runway_hours=72)
        self.assertIn("breach_probability", pred)
        self.assertEqual(log.calibration()["scored_count"], 0)
        log.ingest_snapshot("webeoc", "2026-12-27T00:00:00+00:00", [])
        cal = log.calibration()
        self.assertEqual(cal["scored_count"], 1)
        self.assertIsNotNone(cal["median_abs_pct_error"])
        self.assertIn(cal["p80_coverage"], (0.0, 1.0))
        self.assertFalse(cal["calibrated"])

    def test_retrain_counts_completed(self):
        log = ClosureLogger()
        log.ingest_snapshot("webeoc", "2026-12-20T00:00:00+00:00", [REC])
        log.ingest_snapshot("webeoc", "2026-12-27T00:00:00+00:00", [])
        counts = log.retrain_from_completed()
        self.assertEqual(counts["flood_cyclone"], 8)  # 7 seed + 1 completed


class SeedTests(unittest.TestCase):
    def test_seed_csv_import(self):
        seed = load_seed_csv(SEED)
        self.assertEqual(seed["row_count"], 109)
        self.assertEqual(seed["known_duration_count"], 15)

    def test_import_seed_into_logger(self):
        log = ClosureLogger()
        result = log.import_seed(SEED)
        self.assertEqual(result["row_count"], 109)
        self.assertGreater(result["imported"], 100)
        again = log.import_seed(SEED)
        self.assertEqual(again["imported"], 0)


if __name__ == "__main__":
    unittest.main()

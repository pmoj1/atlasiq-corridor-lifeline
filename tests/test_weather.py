"""Analyst fields retain provider gaps rather than inventing map values."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import unittest
from unittest.mock import patch, MagicMock
from urllib.parse import parse_qs, urlparse

from corridor_lifeline import weather


class AnalystForecastTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        self.site = dict(name="Test", lat=-30.75, lon=121.47)
        self.row = dict(latitude=-30.75, longitude=121.47, utc_offset_seconds=0,
                        hourly_units=dict(weather.UNITS), hourly={
                            "time": [(self.now + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(48)],
                            "temperature_2m": [22] * 48, "wind_speed_10m": [15] * 48,
                            "precipitation": [1.5] * 48})

    def with_analyst_fields(self):
        values = dict(relative_humidity_2m=65, dew_point_2m=16, pressure_msl=1012,
                      wind_direction_10m=270, cloud_cover=90)
        for key, value in values.items():
            self.row["hourly_units"][key] = weather.ANALYST_FIELDS[key][1]
            self.row["hourly"][key] = [value] * 48

    def test_analyst_values_and_original_fields(self):
        self.with_analyst_fields()
        hour = weather.series(self.row, self.site, self.now)["hours"][0]
        self.assertEqual((hour["rh_pct"], hour["dewpoint_c"], hour["pressure_hpa"],
                          hour["wind_direction_deg"], hour["cloud_pct"]), (65, 16, 1012, 270, 90))
        self.assertEqual(hour["rain_mm"], 1.5)

    def test_optional_gaps_preserve_valid_base_forecast(self):
        hour = weather.series(self.row, self.site, self.now)["hours"][0]
        self.assertIsNone(hour["pressure_hpa"])
        self.assertEqual(hour["temp_c"], 22)
        self.assertEqual(hour["exposure"], "below threshold")

    def test_wrong_units_incomplete_arrays_and_out_of_range_are_null(self):
        self.with_analyst_fields()
        self.row["hourly_units"]["pressure_msl"] = "Pa"
        self.row["hourly"]["cloud_cover"] = [5]
        self.row["hourly"]["wind_direction_10m"][0] = 361
        self.row["hourly"]["relative_humidity_2m"][0] = True
        self.row["hourly"]["dew_point_2m"][0] = float("nan")
        hour = weather.series(self.row, self.site, self.now)["hours"][0]
        for field, *_ in weather.ANALYST_FIELDS.values():
            self.assertIsNone(hour[field])

    def test_optional_fields_do_not_relax_stale_window_or_core_units(self):
        self.with_analyst_fields()
        with self.assertRaises(ValueError):
            weather.series(self.row, self.site, self.now + timedelta(days=1))
        self.row["hourly_units"]["precipitation"] = "inch"
        with self.assertRaises(ValueError):
            weather.series(self.row, self.site, self.now)

    def test_query_and_partial_metadata(self):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps([self.row]).encode()
        with patch.object(weather, "_cache", None), patch.object(weather, "NATIONAL_SITES", [("Test", "WA", -30.75, 121.47)]), patch.object(weather, "urlopen", return_value=response) as fetch:
            result = weather.forecast()
        params = parse_qs(urlparse(fetch.call_args.args[0]).query)
        self.assertIn("pressure_msl", params["hourly"][0])
        self.assertEqual(params["models"], ["ecmwf_aifs025_single"])
        self.assertEqual(result["status"], "partial")
        self.assertIsNone(result["model_run_at"])
        self.assertIn("not a continuous", result["coverage"])

    def test_corridor_sites_match_existing_reference_localities(self):
        config = json.loads((Path(__file__).resolve().parents[1] / "config" / "locations.json").read_text())
        sites = {name: (lat, lon) for name, state, lat, lon in weather.NATIONAL_SITES}
        self.assertEqual(len(sites), len(weather.NATIONAL_SITES))
        for point in config["points"]:
            self.assertEqual(sites[point["name"]], (point["lat"], point["lon"]))
        self.assertTrue({"Darwin", "Burnie", "Gove", "Newcastle"} <= sites.keys())

    def test_full_site_query_retains_each_site_without_hardcoded_count(self):
        rows = []
        for name, state, lat, lon in weather.NATIONAL_SITES:
            row = dict(self.row, latitude=lat, longitude=lon)
            rows.append(row)
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(rows).encode()
        with patch.object(weather, "_cache", None), patch.object(weather, "urlopen", return_value=response) as fetch:
            result = weather.forecast()
        params = parse_qs(urlparse(fetch.call_args.args[0]).query)
        self.assertEqual(len(params["latitude"][0].split(",")), len(weather.NATIONAL_SITES))
        self.assertEqual(len(result["sites"]), len(weather.NATIONAL_SITES))
        self.assertEqual([s["name"] for s in result["sites"]], [s[0] for s in weather.NATIONAL_SITES])


if __name__ == "__main__":
    unittest.main()

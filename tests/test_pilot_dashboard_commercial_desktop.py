"""Commercial desktop dashboard contract: integrations, real map, privacy."""
from pathlib import Path
import unittest

ASSETS = Path(__file__).resolve().parents[1] / "corridor_lifeline" / "dashboard_assets"


class DashboardCommercialDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (ASSETS / "dashboard.html").read_text()
        cls.css = (ASSETS / "dashboard.css").read_text()
        cls.js = (ASSETS / "dashboard.js").read_text()

    def test_no_tenant_or_email_on_surface(self):
        self.assertNotIn("principal-label", self.html)
        self.assertNotIn("Tenant: ", self.js)
        self.assertIn("Pilot workspace", self.html)

    def test_integrations_strip_covers_all_feeds(self):
        self.assertIn("integration-strip", self.html)
        for feed in ("Corridors", "WA road notices", "Hazards", "Weather",
                     "Agents", "Approvals", "Audit"):
            self.assertIn(feed, self.js)
        self.assertIn("STALE", self.js)
        self.assertIn("SYNTHETIC", self.js)

    def test_real_map_tiles_attributed_with_fallback(self):
        self.assertIn("tiles.openfreemap.org/styles/dark", self.js)
        self.assertIn("© OpenStreetMap contributors", self.js)
        self.assertIn("corridor-svg", self.html)  # schematic fallback kept
        self.assertIn("synthetic corridor overlay", self.js)

    def test_desktop_only_and_hidden_fix(self):
        self.assertIn("min-width:1180px", self.css)
        self.assertIn(".login-view[hidden],.app[hidden]{display:none}", self.css)
        self.assertNotIn("@media (max-width:980px)", self.css)


if __name__ == "__main__":
    unittest.main()

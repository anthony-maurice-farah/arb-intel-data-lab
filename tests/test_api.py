"""Check real local API behavior and its isolation from arbitrary files/input."""

import unittest
from unittest.mock import patch

try:
    from fastapi.testclient import TestClient
except ImportError:
    TestClient = None


@unittest.skipIf(TestClient is None, "Optional API dependencies are not installed")
class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from api import app
        cls.client = TestClient(app)

    def test_live_index_cannot_mislabel_execution(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn('<meta name="execution-mode" content="live">', response.text)
        self.assertNotIn('<meta name="execution-mode" content="recorded">', response.text)

    def test_catalog_has_six_descriptors_without_recorded_steps(self):
        data = self.client.get("/api/catalog").json()
        self.assertEqual(data["mode"], "live")
        self.assertEqual(len(data["scenarios"]), 6)
        for scenario in data["scenarios"]:
            self.assertNotIn("steps", scenario)
            self.assertTrue(scenario["principle"])

    def test_post_runs_again_and_uses_isolated_storage(self):
        from arb_lab.scenarios import run_scenario
        with patch("api.run_scenario", wraps=run_scenario) as run:
            first = self.client.post("/api/replays/atomic-retry")
            second = self.client.post("/api/replays/atomic-retry")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(run.call_count, 2)
        self.assertEqual(first.json(), second.json())
        self.assertTrue(any(d["kind"] == "rollback" for step in first.json()["steps"] for d in step["decisions"]))

    def test_unknown_scenario_never_enters_engine(self):
        with patch("api.run_scenario") as run:
            response = self.client.post("/api/replays/not-a-scenario")
        self.assertEqual(response.status_code, 404)
        run.assert_not_called()

    def test_only_named_static_assets_are_served(self):
        for path in ("/api.py", "/COPYRIGHT.md", "/replays.json", "/.git/config", "/%2e%2e/api.py"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.get("/app.js").status_code, 200)

    def test_no_public_cors_or_cached_results(self):
        response = self.client.get("/api/catalog", headers={"Origin": "https://unrelated.example"})
        self.assertNotIn("access-control-allow-origin", response.headers)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertIn("frame-ancestors 'none'", response.headers["content-security-policy"])


if __name__ == "__main__":
    unittest.main()

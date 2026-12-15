"""Observable replay outcomes and the contract consumed by the explorer."""

import json
import unittest

from arb_lab.scenarios import build_catalog, run_scenario, scenario_ids


class ScenarioTests(unittest.TestCase):
    def test_catalog_contract_and_counter_consistency(self):
        catalog = build_catalog()
        self.assertEqual(catalog["schema_version"], 1)
        self.assertEqual(catalog["mode"], "recorded")
        self.assertEqual(len(catalog["scenarios"]), 6)
        self.assertEqual([s["id"] for s in catalog["scenarios"]], scenario_ids())
        encoded = json.dumps(catalog, allow_nan=False)
        self.assertNotIn("/tmp/", encoded)
        self.assertNotIn("/workspace/", encoded)
        kinds = {"accepted", "duplicate", "rejected", "out_of_order", "rollback", "blocked",
                 "backup_ok", "backup_failed", "expired", "info"}
        for scenario in catalog["scenarios"]:
            with self.subTest(scenario=scenario["id"]):
                self.assertEqual(set(scenario), {"id", "label", "summary", "lesson", "principle", "steps"})
                self.assertGreaterEqual(len(scenario["steps"]), 3)
                previous = dict.fromkeys(("received", "inserted", "duplicates", "rejected", "out_of_order"), 0)
                for step in scenario["steps"]:
                    self.assertEqual(set(step), {"title", "at", "message", "operation", "metrics", "quotes",
                                                 "decisions", "storage", "input"})
                    self.assertTrue(step["at"].endswith("Z"))
                    metrics, storage, quotes = step["metrics"], step["storage"], step["quotes"]
                    for name, count in metrics.items():
                        self.assertIs(type(count), int, name)
                        self.assertGreaterEqual(count, 0)
                    for name in previous:
                        self.assertGreaterEqual(metrics[name], previous[name])
                        previous[name] = metrics[name]
                    self.assertEqual(metrics["latest_count"], len(quotes))
                    self.assertEqual(metrics["latest_count"], storage["latest"])
                    self.assertEqual(metrics["history_count"], storage["history"])
                    self.assertEqual(metrics["fresh_count"] + metrics["stale_count"], len(quotes))
                    self.assertEqual(metrics["fresh_count"], sum(q["status"] == "fresh" for q in quotes))
                    self.assertLessEqual(storage["snapshots"], storage["history"])
                    for quote in quotes:
                        self.assertEqual(set(quote), {"key", "source", "event", "market", "outcome", "value",
                                                     "source_updated_at", "received_at", "age_s", "status", "detail"})
                        self.assertIn(quote["status"], {"fresh", "stale", "clock_skew"})
                        self.assertIsInstance(quote["value"], str)
                        self.assertEqual(len(json.loads(quote["key"])), 7)
                    self.assertTrue(all(decision["kind"] in kinds and decision["reason"] for decision in step["decisions"]))

    def test_fresh_runs_are_deterministic_and_independent(self):
        first, second = build_catalog(), build_catalog()
        self.assertEqual(first, second)  # Actual hashes agree within this SQLite runtime.
        first["scenarios"][0]["steps"][0]["quotes"][0]["value"] = "tampered"
        self.assertEqual(second, build_catalog())

    def test_unknown_scenario_is_rejected(self):
        for unknown in ("missing", "../live.sqlite", ""):
            with self.subTest(unknown=unknown), self.assertRaises(KeyError):
                run_scenario(unknown)

    def test_duplicate_replay_then_one_change(self):
        seed, duplicate, changed = run_scenario("healthy-duplicates")["steps"]
        self.assertEqual(seed["storage"]["history"], 2)
        self.assertEqual(duplicate["storage"], seed["storage"])
        self.assertEqual(duplicate["metrics"]["duplicates"], 2)
        self.assertEqual(changed["storage"]["history"], seed["storage"]["history"] + 1)
        self.assertEqual(changed["storage"]["latest"], seed["storage"]["latest"])

    def test_recent_receipt_cannot_renew_stale_source(self):
        seed, repeated, stale, recovered = run_scenario("stale-arrival")["steps"]
        self.assertEqual(repeated["metrics"]["fresh_count"], 1)
        self.assertEqual(stale["metrics"]["fresh_count"], 0)
        self.assertEqual(stale["quotes"][0]["source_updated_at"], seed["quotes"][0]["source_updated_at"])
        self.assertEqual(stale["quotes"][0]["received_at"], seed["quotes"][0]["received_at"])
        self.assertGreater(stale["input"]["received_at"], seed["input"]["received_at"])
        self.assertEqual(recovered["metrics"]["fresh_count"], 1)

    def test_invalid_and_delayed_records_leave_good_revision_intact(self):
        steps = run_scenario("validation-ordering")["steps"]
        original = steps[0]["quotes"][0]
        for step in steps[1:5]:
            self.assertEqual(step["storage"]["history"], 1)
            self.assertEqual(step["quotes"][0]["value"], original["value"])
            self.assertEqual(step["quotes"][0]["source_updated_at"], original["source_updated_at"])
        final = steps[-1]
        same_identity = next(q for q in final["quotes"] if q["key"] == original["key"])
        self.assertNotEqual(same_identity["event"], original["event"])
        self.assertEqual(final["metrics"]["rejected"], 3)
        self.assertEqual(final["metrics"]["out_of_order"], 2)
        self.assertEqual(final["storage"]["latest"], 3)

    def test_rollback_preserves_state_and_retry_commits(self):
        seed, failed, retried, duplicate = run_scenario("atomic-retry")["steps"]
        self.assertEqual(seed["storage"], failed["storage"])
        self.assertEqual(seed["quotes"][0]["value"], failed["quotes"][0]["value"])
        self.assertIn("rollback", {d["kind"] for d in failed["decisions"]})
        self.assertEqual(retried["storage"]["history"], 2)
        self.assertEqual(duplicate["storage"], retried["storage"])

    def test_failed_backup_keeps_actual_previous_digest_and_restore_point(self):
        steps = run_scenario("backup-recovery")["steps"]
        verified, failure, recovery = (steps[i]["storage"] for i in (1, 3, 4))
        self.assertEqual(len(verified["backup_after_sha256"]), 64)
        self.assertEqual(failure["backup_before_sha256"], verified["backup_after_sha256"])
        self.assertEqual(failure["backup_after_sha256"], verified["backup_after_sha256"])
        self.assertEqual(failure["backup_rows"], 1)
        self.assertNotEqual(recovery["backup_after_sha256"], failure["backup_after_sha256"])
        self.assertEqual(recovery["backup_rows"], 2)

    def test_disk_guard_blocks_intake_without_stopping_aging(self):
        seed, blocked, stale, recovered = run_scenario("disk-guard")["steps"]
        for step in (blocked, stale):
            self.assertEqual(step["metrics"]["received"], seed["metrics"]["received"])
            self.assertEqual(step["storage"]["history"], seed["storage"]["history"])
            self.assertIn("blocked", {d["kind"] for d in step["decisions"]})
        self.assertEqual(stale["metrics"]["fresh_count"], 0)
        self.assertIn("expired", {d["kind"] for d in stale["decisions"]})
        self.assertEqual(recovered["metrics"]["fresh_count"], 1)
        self.assertEqual(recovered["storage"]["history"], 2)


if __name__ == "__main__":
    unittest.main()

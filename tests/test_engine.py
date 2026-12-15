"""Observable guarantees of the illustrative SQLite intake engine.

Every test owns a temporary database and a logical clock. These checks
exercise the new lab implementation, not the private PostgreSQL application.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from arb_lab.engine import FeedEngine, ValidationError, canonical_key


def quote(**changes: object) -> dict[str, object]:
    record: dict[str, object] = {
        "provider": "source-a",
        "event_id": "event-1",
        "market": "totals",
        "outcome": "over",
        "line": "45.50",
        "value": "2.10",
        "source_updated_at": "2030-01-15T12:00:00Z",
        "display_name": "Synthetic Alpha / Beta",
    }
    record.update(changes)
    return record


class CanonicalIdentityTests(unittest.TestCase):
    def test_equivalent_decimal_lines_and_display_renames_keep_identity(self) -> None:
        original = canonical_key(quote())
        for line in ("45.5", "45.5000", Decimal("45.50")):
            with self.subTest(line=line):
                self.assertEqual(
                    canonical_key(quote(line=line, display_name="A new display label")),
                    original,
                )

    def test_each_identity_dimension_and_signed_line_stay_distinct(self) -> None:
        original = canonical_key(quote())
        alternatives = {
            "provider": "source-b",
            "event_id": "event-2",
            "market": "spreads",
            "period": "first_period",
            "line": "-45.5",
            "scope": "regulation",
            "outcome": "under",
        }
        for field, value in alternatives.items():
            with self.subTest(field=field):
                self.assertNotEqual(canonical_key(quote(**{field: value})), original)
        self.assertNotEqual(canonical_key(quote(line=None)), canonical_key(quote(line="0")))


class FeedEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.engine = self.enterContext(
            FeedEngine(
                Path(directory.name) / "intake.sqlite",
                events={"event-1": "Alpha / Beta", "event-2": "Gamma / Delta"},
            )
        )

    def view(self, at: str = "2030-01-15T12:01:00Z") -> dict:
        return self.engine.view(now=at)

    def counts(self) -> dict[str, int]:
        storage = self.view()["storage"]
        return {name: storage[name] for name in ("snapshots", "history", "latest")}

    def test_valid_batch_is_persisted_with_separate_latest_and_history_counts(self) -> None:
        decisions = self.engine.ingest(
            [quote(), quote(outcome="under", value="1.95")],
            received_at="2030-01-15T12:00:01Z",
        )
        self.assertEqual([item["kind"] for item in decisions], ["accepted", "accepted"])
        self.assertEqual(self.counts(), {"snapshots": 1, "history": 2, "latest": 2})
        state = self.view()
        self.assertEqual(state["metrics"]["received"], 2)
        self.assertEqual(state["metrics"]["inserted"], 2)
        self.assertEqual(state["metrics"]["fresh_count"], 2)
        self.assertEqual(
            {Decimal(row["value"]) for row in state["quotes"]},
            {Decimal("2.1"), Decimal("1.95")},
        )

    def test_same_identity_mixed_batch_uses_earlier_accepted_revisions(self) -> None:
        batch = [
            quote(source_updated_at="2030-01-15T12:00:10Z"),
            quote(source_updated_at="2030-01-15T12:00:10Z"),
            quote(value="9.99", source_updated_at="2030-01-15T12:00:10Z"),
            quote(value="1.80", source_updated_at="2030-01-15T12:00:09Z"),
            quote(value="2.25", source_updated_at="2030-01-15T12:00:20Z"),
        ]
        decisions = self.engine.ingest(batch, received_at="2030-01-15T12:00:21Z")

        self.assertEqual(
            [item["kind"] for item in decisions],
            ["accepted", "duplicate", "rejected", "out_of_order", "accepted"],
        )
        state = self.view()
        expected_counters = {
            "received": 5,
            "inserted": 2,
            "duplicates": 1,
            "rejected": 1,
            "out_of_order": 1,
        }
        self.assertEqual(
            {name: state["metrics"][name] for name in expected_counters},
            expected_counters,
        )
        self.assertEqual(self.counts(), {"snapshots": 1, "history": 2, "latest": 1})
        history = self.engine.connection.execute("SELECT value FROM history ORDER BY id").fetchall()
        self.assertEqual([Decimal(row[0]) for row in history], [Decimal("2.10"), Decimal("2.25")])
        self.assertEqual(len(state["quotes"]), 1)
        self.assertEqual(Decimal(state["quotes"][0]["value"]), Decimal("2.25"))
        self.assertEqual(state["quotes"][0]["age_s"], 40)

    def test_duplicate_does_not_add_history_or_refresh_receipt_or_source_age(self) -> None:
        self.engine.ingest([quote()], received_at="2030-01-15T12:00:01Z")
        original = self.view()["quotes"][0]
        decisions = self.engine.ingest(
            [quote(line="45.5", display_name="A renamed display label")],
            received_at="2030-01-15T12:01:30Z",
        )
        self.assertEqual(decisions[0]["kind"], "duplicate")
        self.assertEqual(self.counts(), {"snapshots": 1, "history": 1, "latest": 1})
        state = self.view("2030-01-15T12:01:31Z")
        current = state["quotes"][0]
        self.assertEqual(current["received_at"], original["received_at"])
        self.assertEqual(current["source_updated_at"], original["source_updated_at"])
        self.assertEqual(current["age_s"], 91)
        self.assertEqual(current["status"], "stale")
        self.assertEqual(state["metrics"]["duplicates"], 1)
        self.assertEqual(state["metrics"]["inserted"], 1)
        self.assertEqual(state["metrics"]["received"], 2)

    def test_newer_source_timestamp_is_a_change_even_if_value_is_identical(self) -> None:
        self.engine.ingest([quote()], received_at="2030-01-15T12:00:01Z")
        decisions = self.engine.ingest(
            [quote(source_updated_at="2030-01-15T12:00:30Z")],
            received_at="2030-01-15T12:00:31Z",
        )
        self.assertEqual(decisions[0]["kind"], "accepted")
        self.assertEqual(self.counts(), {"snapshots": 2, "history": 2, "latest": 1})
        self.assertEqual(self.view()["quotes"][0]["age_s"], 30)
        self.assertEqual(self.view()["metrics"]["inserted"], 2)

    def test_older_source_timestamp_cannot_overwrite_even_with_newer_receipt(self) -> None:
        self.engine.ingest(
            [quote(source_updated_at="2030-01-15T12:01:00Z")],
            received_at="2030-01-15T12:01:01Z",
        )
        before = self.view("2030-01-15T12:01:03Z")["quotes"]
        decisions = self.engine.ingest(
            [quote(value="9.99", source_updated_at="2030-01-15T12:00:59Z")],
            received_at="2030-01-15T12:01:02Z",
        )
        self.assertEqual(decisions[0]["kind"], "out_of_order")
        self.assertEqual(self.view("2030-01-15T12:01:03Z")["quotes"], before)
        self.assertEqual(self.counts(), {"snapshots": 1, "history": 1, "latest": 1})
        self.assertEqual(self.view()["metrics"]["out_of_order"], 1)

    def test_older_receipt_is_rejected_even_when_source_timestamp_is_newer(self) -> None:
        self.engine.ingest(
            [quote(source_updated_at="2030-01-15T12:00:30Z")],
            received_at="2030-01-15T12:00:40Z",
        )
        before = self.view()["quotes"]
        decisions = self.engine.ingest(
            [quote(value="8.88", source_updated_at="2030-01-15T12:00:31Z")],
            received_at="2030-01-15T12:00:39Z",
        )
        self.assertEqual(decisions[0]["kind"], "out_of_order")
        self.assertEqual(self.view()["quotes"], before)
        self.assertEqual(self.counts()["history"], 1)

    def test_equal_source_timestamp_with_different_value_is_a_rejected_conflict(self) -> None:
        self.engine.ingest([quote()], received_at="2030-01-15T12:00:01Z")
        before = self.view()["quotes"]
        decisions = self.engine.ingest(
            [quote(value="2.20")], received_at="2030-01-15T12:00:02Z"
        )
        self.assertEqual(decisions[0]["kind"], "rejected")
        self.assertTrue(decisions[0]["reason"])
        self.assertEqual(self.view()["quotes"], before)
        self.assertEqual(self.counts(), {"snapshots": 1, "history": 1, "latest": 1})

    def test_unknown_event_is_rejected_without_persisting_anything(self) -> None:
        decisions = self.engine.ingest(
            [quote(event_id="unregistered-event")],
            received_at="2030-01-15T12:00:01Z",
        )
        self.assertEqual(decisions[0]["kind"], "rejected")
        self.assertTrue(decisions[0]["reason"])
        self.assertEqual(self.counts(), {"snapshots": 0, "history": 0, "latest": 0})
        self.assertEqual(self.view()["metrics"]["rejected"], 1)

    def test_invalid_decimal_values_are_auditable_rejections(self) -> None:
        invalid = [2.1, True, "NaN", "Infinity", "-Infinity", "not-a-number"]
        for value in invalid:
            with self.subTest(value=value):
                decisions = self.engine.ingest(
                    [quote(value=value)], received_at="2030-01-15T12:00:01Z"
                )
                self.assertEqual(decisions[0]["kind"], "rejected")
                self.assertTrue(decisions[0]["reason"])
        self.assertEqual(self.counts(), {"snapshots": 0, "history": 0, "latest": 0})
        self.assertEqual(self.view()["metrics"]["rejected"], len(invalid))

    def test_integer_and_decimal_inputs_are_accepted_without_float_rounding(self) -> None:
        for value in (2, Decimal("2.123456789123")):
            with self.subTest(value=value):
                decisions = self.engine.ingest(
                    [quote(value=value, provider=f"synthetic-{value}")],
                    received_at="2030-01-15T12:00:01Z",
                )
                self.assertEqual(decisions[0]["kind"], "accepted")
        actual = {Decimal(row["value"]) for row in self.view()["quotes"]}
        self.assertEqual(actual, {Decimal("2"), Decimal("2.123456789123")})

    def test_missing_and_naive_source_timestamps_are_rejected_before_storage(self) -> None:
        missing = quote()
        missing.pop("source_updated_at")
        for record in (missing, quote(source_updated_at="2030-01-15T12:00:00")):
            with self.subTest(record=record):
                decisions = self.engine.ingest(
                    [record], received_at="2030-01-15T12:00:01Z"
                )
                self.assertEqual(decisions[0]["kind"], "rejected")
        self.assertEqual(self.counts(), {"snapshots": 0, "history": 0, "latest": 0})

    def test_malformed_batch_and_naive_receipt_raise_validation_error(self) -> None:
        for malformed in (None, "not a record list", {"record": quote()}):
            with self.subTest(batch=malformed), self.assertRaises(ValidationError):
                self.engine.ingest(malformed, received_at="2030-01-15T12:00:01Z")
        with self.assertRaises(ValidationError):
            self.engine.ingest([quote()], received_at="2030-01-15T12:00:01")
        self.assertEqual(self.counts(), {"snapshots": 0, "history": 0, "latest": 0})

    def test_freshness_boundary_is_based_on_source_time(self) -> None:
        self.engine.ingest([quote()], received_at="2030-01-15T12:01:20Z")
        boundary = self.view("2030-01-15T12:01:30Z")
        expired = self.view("2030-01-15T12:01:31Z")
        self.assertEqual(boundary["quotes"][0]["age_s"], 90)
        self.assertEqual(boundary["quotes"][0]["status"], "fresh")
        self.assertEqual(boundary["metrics"]["fresh_count"], 1)
        self.assertEqual(expired["quotes"][0]["status"], "stale")
        self.assertEqual(expired["metrics"]["fresh_count"], 0)
        self.assertEqual(expired["metrics"]["stale_count"], 1)

    def test_future_source_time_beyond_tolerance_is_not_counted_fresh(self) -> None:
        self.engine.ingest(
            [quote(source_updated_at="2030-01-15T12:00:10Z")],
            received_at="2030-01-15T12:00:10Z",
        )
        tolerance = self.view("2030-01-15T12:00:05Z")
        skewed = self.view("2030-01-15T12:00:04Z")
        self.assertEqual(tolerance["quotes"][0]["status"], "fresh")
        self.assertEqual(skewed["quotes"][0]["age_s"], -6)
        self.assertEqual(skewed["quotes"][0]["status"], "clock_skew")
        self.assertEqual(skewed["metrics"]["fresh_count"], 0)

    def test_failed_batch_rolls_back_snapshot_and_quotes_then_retry_succeeds(self) -> None:
        self.engine.ingest([quote()], received_at="2030-01-15T12:00:01Z")
        before = self.view()
        batch = [
            quote(value="2.25", source_updated_at="2030-01-15T12:00:30Z"),
            quote(outcome="under", value="1.85", source_updated_at="2030-01-15T12:00:30Z"),
        ]
        decisions = self.engine.ingest(
            batch,
            received_at="2030-01-15T12:00:31Z",
            fail_after_snapshot=True,
        )
        self.assertIn("rollback", {item["kind"] for item in decisions})
        after = self.view()
        self.assertEqual(after["quotes"], before["quotes"])
        self.assertEqual(self.counts(), {"snapshots": 1, "history": 1, "latest": 1})
        self.assertEqual(after["metrics"]["inserted"], before["metrics"]["inserted"])
        self.assertGreater(after["metrics"]["rejected"], before["metrics"]["rejected"])

        retry = self.engine.ingest(batch, received_at="2030-01-15T12:00:31Z")
        self.assertEqual([item["kind"] for item in retry], ["accepted", "accepted"])
        self.assertEqual(self.counts(), {"snapshots": 2, "history": 3, "latest": 2})
        self.assertEqual(
            {Decimal(row["value"]) for row in self.view()["quotes"]},
            {Decimal("2.25"), Decimal("1.85")},
        )

    def test_disk_guard_blocks_intake_but_age_advances_and_recovery_accepts_retry(self) -> None:
        self.engine.ingest([quote()], received_at="2030-01-15T12:00:01Z")
        original_receipt = self.view()["quotes"][0]["received_at"]
        newer = quote(value="2.25", source_updated_at="2030-01-15T12:00:30Z")
        decisions = self.engine.ingest(
            [newer], received_at="2030-01-15T12:00:31Z", free_mb=255, min_free_mb=256
        )
        self.assertEqual(decisions[0]["kind"], "blocked")
        self.assertEqual(self.counts(), {"snapshots": 1, "history": 1, "latest": 1})
        stale = self.view("2030-01-15T12:01:31Z")
        self.assertEqual(stale["quotes"][0]["received_at"], original_receipt)
        self.assertEqual(stale["quotes"][0]["status"], "stale")
        self.assertEqual(stale["metrics"]["fresh_count"], 0)

        retry = self.engine.ingest(
            [newer], received_at="2030-01-15T12:01:31Z", free_mb=256, min_free_mb=256
        )
        self.assertEqual(retry[0]["kind"], "accepted")
        self.assertEqual(self.view("2030-01-15T12:01:31Z")["quotes"][0]["status"], "fresh")
        self.assertEqual(self.counts(), {"snapshots": 2, "history": 2, "latest": 1})


if __name__ == "__main__":
    unittest.main()

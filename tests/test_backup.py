"""Real-file verification of backup promotion and recovery points."""

from __future__ import annotations

from decimal import Decimal
import hashlib
from pathlib import Path
import sqlite3
import tempfile
import unittest

from arb_lab.backup import create_backup, read_backup
from arb_lab.engine import FeedEngine


def quote(value: str = "2.10", updated: str = "2030-01-15T12:00:00Z") -> dict[str, str]:
    return {
        "provider": "source-a",
        "event_id": "event-1",
        "market": "totals",
        "outcome": "over",
        "line": "45.5",
        "value": value,
        "source_updated_at": updated,
    }


class BackupTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.backups = self.root / "backups"
        self.backups.mkdir()
        self.destination = self.backups / "verified.sqlite"
        self.engine = self.enterContext(
            FeedEngine(self.root / "live.sqlite", events={"event-1": "Alpha / Beta"})
        )
        self.engine.ingest([quote()], received_at="2030-01-15T12:00:01Z")

    def digest(self) -> str:
        return hashlib.sha256(self.destination.read_bytes()).hexdigest()

    def advance_live_database(self) -> None:
        self.engine.ingest(
            [quote("2.30", "2030-01-15T12:00:30Z")],
            received_at="2030-01-15T12:00:31Z",
        )

    def assert_only_verified_destination_remains(self) -> None:
        self.assertEqual(list(self.backups.iterdir()), [self.destination])

    def test_success_is_a_real_readable_database_with_actual_digest_and_rows(self) -> None:
        result = create_backup(self.engine, self.destination)
        self.assertTrue(result.ok, result.reason)
        self.assertIsNone(result.before_sha256)
        self.assertEqual(result.after_sha256, self.digest())
        self.assertEqual(result.restored_rows, 1)

        with sqlite3.connect(f"{self.destination.as_uri()}?mode=ro", uri=True) as connection:
            self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        restored = read_backup(self.destination)
        self.assertEqual(restored["snapshots"], 1)
        self.assertEqual(restored["history"], 1)
        self.assertEqual(len(restored["latest"]), 1)
        self.assertEqual(Decimal(restored["latest"][0]["value"]), Decimal("2.10"))
        self.assert_only_verified_destination_remains()

    def test_backup_remains_a_recovery_point_after_live_database_changes(self) -> None:
        self.assertTrue(create_backup(self.engine, self.destination).ok)
        old_bytes = self.destination.read_bytes()
        self.advance_live_database()

        restored = read_backup(self.destination)
        self.assertEqual(Decimal(restored["latest"][0]["value"]), Decimal("2.10"))
        self.assertEqual(restored["history"], 1)
        live = self.engine.view(now="2030-01-15T12:01:00Z")
        self.assertEqual(Decimal(live["quotes"][0]["value"]), Decimal("2.30"))
        self.assertEqual(live["storage"]["history"], 2)
        self.assertEqual(self.destination.read_bytes(), old_bytes)

    def test_new_verified_backup_restores_latest_values_and_replaces_previous_copy(self) -> None:
        self.assertTrue(create_backup(self.engine, self.destination).ok)
        previous = self.digest()
        self.advance_live_database()

        result = create_backup(self.engine, self.destination)
        self.assertTrue(result.ok, result.reason)
        self.assertEqual(result.before_sha256, previous)
        self.assertEqual(result.after_sha256, self.digest())
        self.assertNotEqual(result.after_sha256, previous)
        self.assertEqual(result.restored_rows, 1)
        restored = read_backup(self.destination)
        self.assertEqual(Decimal(restored["latest"][0]["value"]), Decimal("2.30"))
        self.assertEqual(restored["history"], 2)
        self.assertEqual(restored["snapshots"], 2)
        self.assert_only_verified_destination_remains()

    def assert_failed_backup_preserves_previous_copy(self, fault: str) -> None:
        self.assertTrue(create_backup(self.engine, self.destination).ok)
        old_bytes = self.destination.read_bytes()
        old_digest = self.digest()
        self.advance_live_database()

        result = create_backup(self.engine, self.destination, fault=fault)
        self.assertFalse(result.ok)
        self.assertTrue(result.reason)
        self.assertEqual(result.before_sha256, old_digest)
        self.assertEqual(result.after_sha256, old_digest)
        self.assertEqual(self.destination.read_bytes(), old_bytes)
        restored = read_backup(self.destination)
        self.assertEqual(Decimal(restored["latest"][0]["value"]), Decimal("2.10"))
        self.assertEqual(restored["history"], 1)
        self.assert_only_verified_destination_remains()

    def test_empty_candidate_preserves_previous_verified_backup_and_cleans_up(self) -> None:
        self.assert_failed_backup_preserves_previous_copy("empty")

    def test_truncated_candidate_preserves_previous_verified_backup_and_cleans_up(self) -> None:
        self.assert_failed_backup_preserves_previous_copy("truncated")

    def test_failed_first_attempt_does_not_publish_an_empty_or_truncated_backup(self) -> None:
        for fault in ("empty", "truncated"):
            with self.subTest(fault=fault):
                result = create_backup(self.engine, self.destination, fault=fault)
                self.assertFalse(result.ok)
                self.assertTrue(result.reason)
                self.assertIsNone(result.before_sha256)
                self.assertIsNone(result.after_sha256)
                self.assertFalse(self.destination.exists())
                self.assertEqual(list(self.backups.iterdir()), [])


if __name__ == "__main__":
    unittest.main()

"""Six deterministic experiments run against real isolated SQLite databases."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from arb_lab.backup import create_backup, read_backup
from arb_lab.engine import FeedEngine

_START = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
_EVENTS = {"event-a": "Northbridge / Southbank", "event-b": "Eastmere / Westhaven"}
_DESCRIPTIONS = [
    ("healthy-duplicates", "Healthy + duplicates",
     "Two fictional sources arrive, a batch repeats, and one source changes.",
     "Repeated delivery should not manufacture new history or renew source freshness.",
     "One stored revision per genuine source update."),
    ("stale-arrival", "Fresh arrival, stale source",
     "A newly received batch still carries an old source timestamp.",
     "Evaluate freshness from the source update, and keep receipt time as separate provenance.",
     "A successful delivery does not prove that the underlying value is current."),
    ("validation-ordering", "Validation + ordering",
     "Unknown identities, invalid numbers, conflicts, and delayed updates meet explicit gates.",
     "Validate identities and exact values before writing; make ordering decisions explainable.",
     "The lab rejects time regressions and conflicting values at one source timestamp."),
    ("atomic-retry", "Rollback + retry",
     "An injected failure interrupts a batch after its snapshot is inserted.",
     "A failed batch leaves no partial snapshot or quote revision; the source payload can be retried.",
     "Snapshot, current value, and history commit in one SQLite transaction."),
    ("backup-recovery", "Backup + recovery",
     "A corrupted backup candidate fails validation while the verified recovery point survives.",
     "Restore and query a candidate before promotion, and preserve the previous verified copy on failure.",
     "A backup is promoted only after SQLite integrity checks and an actual restore query pass."),
    ("disk-guard", "Disk guard",
     "A simulated storage shortage pauses intake while existing values keep aging.",
     "Stopping intake must not keep old data classified as fresh; recovery requires a new source update.",
     "Resource protection and freshness evaluation remain independent."),
]


def _at(seconds: int) -> str:
    return (_START + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


def _record(source_time: int = 0, **changes: Any) -> dict[str, Any]:
    record = dict(provider="Atlas", event_id="event-a", market="threshold", period="full_event",
                  line="45.5", scope=None, outcome="above", value="102.25",
                  source_updated_at=_at(source_time))
    record.update(changes)
    return record


class _Replay:
    def __init__(self, engine: FeedEngine, directory: Path):
        self.engine, self.directory = engine, directory
        self.steps: list[dict[str, Any]] = []
        self.backup_state: dict[str, Any] = {}

    def capture(self, title: str, second: int, message: str, operation: str,
                decisions: list[dict[str, str]], raw_input: dict[str, Any] | None = None) -> None:
        state = self.engine.view(_at(second))
        state["storage"].update(self.backup_state)
        self.steps.append(dict(title=title, at=_at(second), message=message, operation=operation,
                               decisions=decisions, input=raw_input, **state))

    def intake(self, title: str, second: int, message: str, records: list[dict[str, Any]],
               *, received_second: int | None = None, **controls: Any) -> None:
        received = _at(second if received_second is None else received_second)
        decisions = self.engine.ingest(records, received, **controls)
        if controls.get("free_mb") is not None:
            for quote in self.engine.view(_at(second))["quotes"]:
                if quote["status"] == "stale":
                    decisions.append(dict(kind="expired", record=quote["key"], reason=(
                        "The 90-second source-age window has elapsed. The freshness gate excludes "
                        "this value while intake is paused; history remains available."
                    )))
        operation = "ingest_with_fault" if controls.get("fail_after_snapshot") else "ingest"
        self.capture(title, second, message, operation, decisions,
                     dict(records=records, received_at=received, controls=controls))

    def backup(self, title: str, second: int, message: str, fault: str | None = None) -> None:
        target = self.directory / "verified.sqlite"
        result = create_backup(self.engine, target, fault=fault)
        rows = len(read_backup(target)["latest"]) if target.exists() else None
        self.backup_state = dict(
            backup_status="verified" if result.ok else "failed; previous verified copy preserved",
            backup_before_sha256=result.before_sha256, backup_after_sha256=result.after_sha256,
            backup_rows=rows,
        )
        self.capture(title, second, message, "backup",
                     [dict(kind="backup_ok" if result.ok else "backup_failed", record="verified backup",
                           reason=result.reason)],
                     dict(action="SQLite backup, read-only integrity check, restore query, then promotion",
                          injected_fault=fault))


def _healthy(replay: _Replay) -> None:
    initial = [_record(), _record(provider="Beacon", outcome="below", value="98.5")]
    replay.intake("Receive two fresh records", 5,
                  "Two fictional source records commit together. Both have source timestamps five seconds old.", initial)
    replay.intake("Replay the same source payload", 15,
                  "Both records are duplicates. Snapshot and history counts remain unchanged, as do stored timestamps.", initial)
    replay.intake("Commit one genuine update", 30,
                  "Atlas publishes a new source timestamp and value. Exactly one history revision is added.",
                  [_record(25, value="103.125")])


def _stale(replay: _Replay) -> None:
    record = _record()
    replay.intake("Start with a fresh source value", 5,
                  "The record is five seconds old when first received.", [record])
    replay.intake("Receive the unchanged value again", 70,
                  "A successful delivery repeats the old source revision. No stored timestamp is refreshed.", [record])
    replay.intake("Cross the freshness boundary", 95,
                  "The attempted receipt is new, but source age is 95 seconds. The batch is a duplicate and the fresh count is zero.", [record])
    replay.intake("Recover with a source update", 120,
                  "A source timestamp from second 119 restores freshness. Recovery comes from new evidence.",
                  [_record(119, value="103.5")])


def _validation(replay: _Replay) -> None:
    replay.intake("Establish a known identity", 10,
                  "An exact decimal value is stored under a canonical tuple of identity fields.", [_record(5)])
    replay.intake("Reject invalid input", 20,
                  "An unregistered event and an infinite decimal are rejected with individual reasons. Neither changes the database.",
                  [_record(15, event_id="unknown-event"), _record(15, value="Infinity")])
    replay.intake("Reject an equal-time conflict", 30,
                  "This lab requires one value per source timestamp. A conflicting value cannot replace the committed revision.",
                  [_record(5, value="999")])
    replay.intake("Reject an older source revision", 40,
                  "A newly received delivery carries an older source timestamp. The current value remains intact.",
                  [_record(3, value="101")])
    replay.intake("Reject an older delivery", 45,
                  "A delayed batch has an earlier receipt timestamp. This lab also rejects that delivery-time regression.",
                  [_record(6, value="104")], received_second=4)
    replay.intake("Preserve exact identity boundaries", 50,
                  "45.50 repeats the existing 45.5 identity. A negative line and the literal scope 'none' create distinct identities; null scope stays distinct.",
                  [_record(5, line="45.50"), _record(46, line="-45.5", value="101.25"),
                   _record(46, scope="none", value="100.75")])
    replay.intake("Accept a valid revision", 60,
                  "A newer source value commits. Its changed display label leaves the canonical identity unchanged.",
                  [_record(55, value="103.25", display_name="Northbridge / Southbank · renamed display")])


def _atomic(replay: _Replay) -> None:
    replay.intake("Seed a committed value", 5,
                  "The database has one snapshot, one history revision, and one current value.", [_record()])
    update = [_record(20, value="104.25")]
    replay.intake("Inject a failure after the snapshot", 25,
                  "The transaction inserts its snapshot, then the fault fires before quote writes. Rollback restores all three table counts and the current value.",
                  update, fail_after_snapshot=True)
    replay.intake("Retry the same source payload", 30,
                  "The retry commits a complete revision. The failed attempt did not consume the update or leave a partial snapshot.", update)
    replay.intake("Confirm the retry is idempotent", 40,
                  "Delivering the committed source revision once more adds no history.", update)


def _backup(replay: _Replay) -> None:
    replay.intake("Seed the live database", 5,
                  "A single synthetic current value is ready for the first recovery point.", [_record()])
    replay.backup("Verify the first recovery point", 10,
                  "SQLite creates a real candidate database. Read-only integrity checks and queries against a restored copy pass before promotion.")
    replay.intake("Advance the live database", 25,
                  "The live database now holds two current records. The previous verified backup still restores its earlier one-record state.",
                  [_record(20, value="104.25"), _record(20, provider="Beacon", outcome="below", value="97.5")])
    replay.backup("Reject a truncated candidate", 30,
                  "The injected fault truncates only the temporary candidate. Validation fails; the previous backup's actual SHA-256 is unchanged and its one record still restores.",
                  fault="truncated")
    replay.backup("Promote a verified replacement", 40,
                  "A fresh candidate passes validation and restore queries. Promotion replaces the recovery point with a verified two-record state.")


def _disk(replay: _Replay) -> None:
    replay.intake("Intake with available storage", 5,
                  "The explicit simulated measurement is 512 MB, above the lab's 256 MB intake threshold.",
                  [_record()], free_mb=512)
    replay.intake("Pause intake below the threshold", 30,
                  "The simulated measurement falls to 64 MB. Intake is skipped before records are counted as received or timestamps change.",
                  [_record(25, value="104.25")], free_mb=64)
    replay.intake("Keep the freshness gate running", 100,
                  "Intake remains paused. The previously stored source value is now stale and excluded from the fresh count; its history is preserved.",
                  [_record(95, value="104.5")], free_mb=64)
    replay.intake("Recover intake and freshness", 120,
                  "Storage returns to a simulated 512 MB. A new source update commits and restores a fresh current value.",
                  [_record(119, value="105.25")], free_mb=512)


_RUNNERS = dict(zip((item[0] for item in _DESCRIPTIONS),
                    (_healthy, _stale, _validation, _atomic, _backup, _disk), strict=True))


def scenario_ids() -> list[str]:
    return [item[0] for item in _DESCRIPTIONS]


def run_scenario(scenario_id: str) -> dict[str, Any]:
    runner = _RUNNERS[scenario_id]  # Unknown IDs fail before any storage is created.
    description = next(item for item in _DESCRIPTIONS if item[0] == scenario_id)
    with TemporaryDirectory(prefix="arb-lab-") as directory:
        path = Path(directory)
        with FeedEngine(path / "live.sqlite", events=_EVENTS) as engine:
            replay = _Replay(engine, path)
            runner(replay)
            return dict(zip(("id", "label", "summary", "lesson", "principle"), description, strict=True),
                        steps=replay.steps)


def build_catalog() -> dict[str, Any]:
    return dict(schema_version=1, project="Arb Intel Data Lab", mode="recorded", provenance=dict(
        engine="Python 3.12 + SQLite", data="Synthetic fixtures",
        execution="Actual isolated Python runs; hosted explorer replays recorded results.",
    ), scenarios=[run_scenario(identifier) for identifier in scenario_ids()])

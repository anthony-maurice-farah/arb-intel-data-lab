"""Exact identities, source-time freshness, and transactional SQLite ingestion.

This is a sequential teaching implementation. Invalid records are rejected with
explicit decisions; accepted revisions in one call commit together. Counters describe this
process's replay, while snapshots, latest values, and history live in SQLite.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping


class ValidationError(ValueError):
    """An input cannot be interpreted without guessing."""


def timestamp(value: str) -> datetime:
    if not isinstance(value, str):
        raise ValidationError("Timestamp must be an ISO 8601 string with a timezone.")
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if result.tzinfo is None or result.utcoffset() is None:
            raise ValueError("timezone required")
        return result.astimezone(UTC)
    except (ValueError, OverflowError) as exc:
        raise ValidationError("Timestamp must be valid and timezone-aware.") from exc


def _stamp(value: str) -> str:
    return timestamp(value).isoformat(timespec="microseconds").replace("+00:00", "Z")


def exact_decimal(value: Any) -> str:
    """A bounded, exact decimal string; neither floats nor lossy rounding."""
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ValidationError("Value must be an exact decimal string, integer, or Decimal.")
    if len(str(value)) > 80:
        raise ValidationError("Decimal exceeds the lab's supported precision.")
    try:
        number = Decimal(value)
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError("Malformed decimal value.") from exc
    if not number.is_finite():
        raise ValidationError("Decimal must be finite.")
    if isinstance(value, str) and not re.fullmatch(
        r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value
    ):
        raise ValidationError("Malformed decimal value.")
    parts = number.as_tuple()
    if len(parts.digits) > 30 or not -12 <= parts.exponent <= 18 or number.adjusted() > 18:
        raise ValidationError("Decimal exceeds the lab's supported precision.")
    if number == 0:
        return "0"
    rendered = format(number, "f")
    return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 120:
        raise ValidationError(f"{field} must be a nonempty string of at most 120 characters.")
    if any(ord(char) < 32 for char in value):
        raise ValidationError(f"{field} cannot contain control characters.")
    return value


def canonical_key(record: Mapping[str, Any]) -> str:
    """JSON tuple encoding distinguishes null, literal strings, and signed lines."""
    try:
        parts = [
            _text(record["provider"], "provider"),
            _text(record["event_id"], "event_id"),
            _text(record["market"], "market"),
            _text(record.get("period", "full_event"), "period"),
            None if record.get("line") is None else exact_decimal(record["line"]),
            None if record.get("scope") is None else _text(record["scope"], "scope"),
            _text(record["outcome"], "outcome"),
        ]
    except (KeyError, TypeError) as exc:
        raise ValidationError("Record is missing a required identity field.") from exc
    return json.dumps(parts, ensure_ascii=True, separators=(",", ":"))


@dataclass(frozen=True)
class _Quote:
    key: str
    provider: str
    event_id: str
    display_name: str
    market: str
    outcome: str
    value: str
    source_updated_at: str
    received_at: str


_SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
 id INTEGER PRIMARY KEY, payload_sha256 TEXT NOT NULL,
 payload_json TEXT NOT NULL, received_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS latest (
 key TEXT PRIMARY KEY, provider TEXT NOT NULL, event_id TEXT NOT NULL,
 display_name TEXT NOT NULL, market TEXT NOT NULL, outcome TEXT NOT NULL,
 value TEXT NOT NULL, source_updated_at TEXT NOT NULL, received_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS history (
 id INTEGER PRIMARY KEY, quote_key TEXT NOT NULL, value TEXT NOT NULL,
 source_updated_at TEXT NOT NULL, received_at TEXT NOT NULL,
 snapshot_id INTEGER NOT NULL REFERENCES snapshots(id)
);
"""


class FeedEngine:
    def __init__(self, db_path: str | Path, events: Mapping[str, str] | None = None):
        self.events = dict(events or {})
        self.connection = sqlite3.connect(str(db_path), isolation_level=None)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.connection.executescript(_SCHEMA)
        self.counters = dict.fromkeys(
            ("received", "inserted", "duplicates", "rejected", "out_of_order"), 0
        )
        self.free_mb: int | None = None

    def __enter__(self) -> FeedEngine:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self.connection.close()

    def _parse(self, record: Any, received_at: str) -> _Quote:
        if not isinstance(record, dict):
            raise ValidationError("Each record must be a JSON object.")
        key = canonical_key(record)
        if record["event_id"] not in self.events:
            raise ValidationError("Unknown event identity; register the event before intake.")
        try:
            return _Quote(
                key, record["provider"], record["event_id"],
                _text(record.get("display_name", self.events[record["event_id"]]), "display_name"),
                record["market"], record["outcome"], exact_decimal(record["value"]),
                _stamp(record["source_updated_at"]), received_at,
            )
        except KeyError as exc:
            raise ValidationError("Record is missing a value or source timestamp.") from exc

    def ingest(
        self, records: list[dict[str, Any]], received_at: str, *,
        fail_after_snapshot: bool = False, free_mb: int | None = None,
        min_free_mb: int = 256,
    ) -> list[dict[str, str]]:
        """Store valid revisions atomically. Fault/disk inputs are explicit lab controls.

        Both source time and delivery time must not regress. A source timestamp
        identifies one value: equal-time conflicts are rejected, while equal-time
        repeats do not renew freshness. This strict policy is chosen for this lab.
        """
        received = _stamp(received_at)
        if not isinstance(records, list):
            raise ValidationError("A batch must be a list of record objects.")
        if type(min_free_mb) is not int or min_free_mb < 0:
            raise ValidationError("Disk threshold must be a nonnegative integer.")
        if free_mb is not None and (type(free_mb) is not int or free_mb < 0):
            raise ValidationError("Disk measurement must be a nonnegative integer.")
        self.free_mb = free_mb
        if free_mb is not None and free_mb < min_free_mb:
            return [dict(kind="blocked", record="batch", reason=(
                f"Simulated disk availability {free_mb} MB is below the {min_free_mb} MB "
                "intake threshold. No records received or timestamps refreshed."
            ))]
        self.counters["received"] += len(records)
        decisions: list[dict[str, str]] = []
        parsed: list[_Quote] = []
        for index, record in enumerate(records):
            try:
                parsed.append(self._parse(record, received))
            except ValidationError as exc:
                self.counters["rejected"] += 1
                decisions.append(dict(kind="rejected", reason=str(exc), record=f"record {index + 1}"))

        revisions: list[_Quote] = []
        staged: dict[str, dict[str, Any]] = {}
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            for quote in parsed:
                old = staged.get(quote.key)
                if old is None:
                    row = self.connection.execute("SELECT * FROM latest WHERE key=?", (quote.key,)).fetchone()
                    old = dict(row) if row is not None else None
                kind, reason = "accepted", "A new source revision was committed."
                if old is not None:
                    if (quote.received_at < old["received_at"]
                            or quote.source_updated_at < old["source_updated_at"]):
                        kind, reason = "out_of_order", "Older source or delivery time cannot overwrite the current revision."
                    elif quote.source_updated_at == old["source_updated_at"]:
                        if quote.value != old["value"]:
                            kind, reason = "rejected", "Timestamp conflict: one source timestamp cannot identify two values."
                        else:
                            kind, reason = "duplicate", "Same identity, source timestamp, and value; no new snapshot, history, or freshness."
                decisions.append(dict(kind=kind, reason=reason, record=quote.key))
                if kind == "accepted":
                    revisions.append(quote)
                    staged[quote.key] = asdict(quote)
                else:
                    counter = "duplicates" if kind == "duplicate" else kind
                    self.counters[counter] += 1
            if revisions:
                payload = json.dumps([asdict(q) for q in parsed], sort_keys=True, separators=(",", ":"))
                snapshot = self.connection.execute(
                    "INSERT INTO snapshots(payload_sha256,payload_json,received_at) VALUES(?,?,?)",
                    (hashlib.sha256(payload.encode()).hexdigest(), payload, received),
                ).lastrowid
                if fail_after_snapshot:
                    raise RuntimeError("Injected failure after snapshot insertion.")
                for quote in revisions:
                    data = asdict(quote)
                    self.connection.execute(
                        """INSERT INTO latest VALUES(:key,:provider,:event_id,:display_name,:market,
                           :outcome,:value,:source_updated_at,:received_at)
                           ON CONFLICT(key) DO UPDATE SET display_name=excluded.display_name,
                           value=excluded.value,source_updated_at=excluded.source_updated_at,
                           received_at=excluded.received_at""", data,
                    )
                    self.connection.execute(
                        "INSERT INTO history(quote_key,value,source_updated_at,received_at,snapshot_id) VALUES(?,?,?,?,?)",
                        (quote.key, quote.value, quote.source_updated_at, received, snapshot),
                    )
            self.connection.execute("COMMIT")
            self.counters["inserted"] += len(revisions)
        except (sqlite3.Error, RuntimeError):
            self.connection.execute("ROLLBACK")
            self.counters["rejected"] += len(revisions)
            reason = ("Injected failure after snapshot insertion; the whole transaction rolled back."
                      if fail_after_snapshot else "SQLite transaction failed; no batch writes committed.")
            decisions = [dict(kind="rollback", reason=reason, record=d["record"])
                         if d["kind"] == "accepted" else d for d in decisions]
        return decisions

    def view(self, now: str) -> dict[str, Any]:
        moment = timestamp(now)
        quotes = []
        for row in self.connection.execute("SELECT * FROM latest ORDER BY key"):
            delta = moment - timestamp(row["source_updated_at"])
            micros = (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds
            status = "clock_skew" if micros < -5_000_000 else "stale" if micros > 90_000_000 else "fresh"
            detail = {
                "fresh": "Source age is within the 90-second window and 5-second clock tolerance.",
                "stale": "Source age exceeds 90 seconds; a newer receipt does not renew it.",
                "clock_skew": "Source timestamp is more than 5 seconds ahead of the replay clock.",
            }[status]
            quotes.append(dict(
                key=row["key"], source=row["provider"], event=row["display_name"],
                market=row["market"], outcome=row["outcome"], value=row["value"],
                source_updated_at=row["source_updated_at"], received_at=row["received_at"],
                age_s=micros / 1_000_000, status=status, detail=detail,
            ))
        counts = {name: self.connection.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
                  for name in ("snapshots", "history", "latest")}
        metrics = dict(self.counters, history_count=counts["history"], latest_count=counts["latest"],
                       fresh_count=sum(q["status"] == "fresh" for q in quotes),
                       stale_count=sum(q["status"] != "fresh" for q in quotes))
        storage = dict(counts, backup_status="not attempted", backup_before_sha256=None,
                       backup_after_sha256=None, backup_rows=None, free_mb=self.free_mb)
        return dict(metrics=metrics, quotes=quotes, storage=storage)

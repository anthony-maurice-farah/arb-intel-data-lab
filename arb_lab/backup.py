"""Promote a SQLite backup only after integrity checks and an actual restore query.

The candidate is in the destination directory, so promotion is one os.replace.
This lab models sequential attempts, not concurrent backup writers or offsite
recovery. A successful check proves the demonstrated queries can be restored.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from arb_lab.engine import FeedEngine


@dataclass(frozen=True)
class BackupResult:
    ok: bool
    before_sha256: str | None
    after_sha256: str | None
    restored_rows: int | None
    reason: str


class BackupValidationError(ValueError):
    pass


def file_sha256(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def _state(connection: sqlite3.Connection) -> dict[str, Any]:
    cursor = connection.execute("SELECT * FROM latest ORDER BY key")
    columns = [column[0] for column in cursor.description]
    latest = [dict(zip(columns, row, strict=True)) for row in cursor]
    return dict(latest=latest,
                snapshots=connection.execute("SELECT count(*) FROM snapshots").fetchone()[0],
                history=connection.execute("SELECT count(*) FROM history").fetchone()[0])


def read_backup(path: str | Path) -> dict[str, Any]:
    """Open read-only, validate, restore to a fresh database, then query it."""
    target = Path(path)
    if not target.is_file() or target.stat().st_size == 0:
        raise BackupValidationError("Candidate database is missing or empty.")
    readonly = sqlite3.connect(target.resolve().as_uri() + "?mode=ro", uri=True)
    restored = sqlite3.connect(":memory:")
    try:
        integrity = readonly.execute("PRAGMA integrity_check").fetchall()
        if integrity != [("ok",)] or readonly.execute("PRAGMA foreign_key_check").fetchall():
            raise BackupValidationError("Candidate failed SQLite integrity checks.")
        readonly.backup(restored)
        return _state(restored)
    finally:
        restored.close()
        readonly.close()


def create_backup(
    engine: FeedEngine, destination: str | Path, *, fault: str | None = None,
) -> BackupResult:
    """Fault injection occurs on the candidate only; the previous copy stays intact."""
    if fault not in (None, "empty", "truncated"):
        raise ValueError("Unknown backup fault; use 'empty' or 'truncated'.")
    target = Path(destination)
    source_path = engine.connection.execute("PRAGMA database_list").fetchone()[2]
    if source_path and Path(source_path).resolve() == target.resolve():
        raise ValueError("A backup destination cannot be the live database.")
    if engine.connection.in_transaction:
        raise ValueError("Commit the source transaction before creating a backup.")
    before = file_sha256(target)
    candidate: Path | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        descriptor, name = tempfile.mkstemp(prefix=target.name + ".", suffix=".pending", dir=target.parent)
        os.close(descriptor)
        candidate = Path(name)
        destination_connection = sqlite3.connect(candidate)
        try:
            engine.connection.backup(destination_connection)
        finally:
            destination_connection.close()
        if fault == "empty":
            candidate.write_bytes(b"")
        elif fault == "truncated":
            candidate.write_bytes(candidate.read_bytes()[:100])
        restored = read_backup(candidate)
        if restored != _state(engine.connection):
            raise BackupValidationError("Restored values or table counts differ from the source.")
        digest = file_sha256(candidate)
        with candidate.open("rb") as handle:
            os.fsync(handle.fileno())
        os.replace(candidate, target)
        return BackupResult(True, before, digest, len(restored["latest"]),
                            "SQLite integrity checks and queries against a restored copy passed; candidate promoted.")
    except (OSError, sqlite3.Error, BackupValidationError) as exc:
        reason = ("Empty candidate failed validation" if fault == "empty" else
                  "Truncated candidate failed validation" if fault == "truncated" else
                  f"Backup attempt failed ({type(exc).__name__})")
        return BackupResult(False, before, file_sha256(target), None,
                            reason + "; no candidate promoted and the previous backup was preserved.")
    finally:
        if candidate is not None:
            candidate.unlink(missing_ok=True)

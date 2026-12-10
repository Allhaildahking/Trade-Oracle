"""Append-only trade record. It survives restarts and prevents duplicate orders."""

from __future__ import annotations

from datetime import UTC, datetime
import json
import os
from pathlib import Path


class Journal:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, event: str, *, at: datetime | None = None, **fields: object) -> None:
        record = {"at": (at or datetime.now(UTC)).isoformat(), "event": event, **fields}
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, default=str) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    def records(self) -> list[dict]:
        """A damaged line raises: trading must not continue on a lost record."""
        if not self.path.exists():
            return []
        with self.path.open(encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]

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
        needs_break = False
        if self.path.exists() and self.path.stat().st_size:
            with self.path.open("rb") as tail:
                tail.seek(-1, 2)
                needs_break = tail.read(1) != b"\n"
        with self.path.open("a", encoding="utf-8") as handle:
            if needs_break:  # a crash left half a line: keep it away from the new record
                handle.write("\n")
            handle.write(json.dumps(record, default=str) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    def records(self) -> list[dict]:
        """Only a torn final line (a crash mid-write) is tolerated; any other damage raises."""
        if not self.path.exists():
            return []
        text = self.path.read_text(encoding="utf-8")
        lines = [line for line in text.splitlines() if line.strip()]
        records = []
        for number, line in enumerate(lines):
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                if number != len(lines) - 1:
                    raise
        return records

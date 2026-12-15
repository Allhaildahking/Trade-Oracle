"""Forex Factory's published weekly calendar export.

The export has no `actual` values, so it protects the news window but does not
add release surprises to the fundamental bias.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import sys

from app.data.finance_calendar import FinanceCalendarProvider
from app.data.http import ProviderError, get_json

EXPORT_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
_IMPACT = {"high": "red", "medium": "orange", "low": "yellow", "holiday": "gray"}
_REFRESH_AFTER = timedelta(hours=1)
_MAX_AGE = timedelta(hours=3)


def fetch_rows() -> list[dict]:
    payload = get_json(EXPORT_URL, headers={"User-Agent": "TradeOracle/0.1"})
    if not isinstance(payload, list) or not payload:
        raise ProviderError("Calendar export is empty or not a list")
    scraped_at = datetime.now(UTC).isoformat()
    rows = []
    for item in payload:
        try:
            when = datetime.fromisoformat(item["date"])
            if when.tzinfo is None:
                raise ValueError("calendar date has no timezone")
            # An unknown impact label must fail loudly, never pass as harmless.
            impact = _IMPACT[str(item["impact"]).lower()]
            currency = str(item["country"]).upper()
            title = str(item["title"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderError(f"Unexpected calendar export row: {item!r}") from exc
        rows.append(
            {
                "currency": currency,
                "impact": impact,
                "event": title,
                "actual": "",
                "forecast": item.get("forecast") or "",
                "previous": item.get("previous") or "",
                "datetime_utc": when.astimezone(UTC).isoformat(),
                "scraped_at": scraped_at,
            }
        )
    return rows


def write_feed(path: Path) -> int:
    rows = fetch_rows()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    temporary.replace(path)
    return len(rows)


class LiveCalendarProvider(FinanceCalendarProvider):
    """Local cache of the export, refreshed hourly and refused after 3 hours."""

    def __init__(self, cache_path: Path | str, notify=None) -> None:
        super().__init__(cache_path, max_age=_MAX_AGE)
        self._notify = notify
        self._last_attempt: datetime | None = None

    def get_events(self, *, countries, start=None, end=None):
        now = datetime.now(UTC)
        age = (
            now - datetime.fromtimestamp(self.feed_path.stat().st_mtime, UTC)
            if self.feed_path.exists()
            else None
        )
        due = age is None or age > _REFRESH_AFTER
        # The export blocks clients that poll too often: wait between attempts.
        recently_tried = (
            self._last_attempt is not None and now - self._last_attempt < timedelta(minutes=15)
        )
        if due and not recently_tried:
            self._last_attempt = now
            try:
                write_feed(self.feed_path)
            except ProviderError as exc:
                print(f"calendar refresh failed: {exc}", file=sys.stderr)
                if self._notify is not None:
                    self._notify(f"Calendar refresh failed: {exc}")
        return super().get_events(countries=countries, start=start, end=end)


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "calendar/calendar.json")
    print(f"Wrote {write_feed(target)} calendar events to {target}")

"""Alpha Vantage news/sentiment adapter.

Used primarily for market-news context. It is intentionally separate from the
price provider so Trade Oracle can swap market-data vendors independently.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
import os
import re

from app.data.base import NewsProvider
from app.data.http import ProviderError, get_json
from app.models.fundamental import NewsItem


def _decimal(value: object) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _parse_timestamp(value: object) -> datetime:
    text = str(value)
    parsed = datetime.strptime(text, "%Y%m%dT%H%M%S")
    return parsed.replace(tzinfo=UTC)


class AlphaVantageNewsProvider(NewsProvider):
    name = "alpha_vantage"

    def __init__(self, api_key: str | None = None) -> None:
        self.api_key = api_key or os.getenv("ALPHA_VANTAGE_API_KEY", "")
        if not self.api_key:
            raise ProviderError("ALPHA_VANTAGE_API_KEY is not configured.")

    def get_news(
        self,
        *,
        currencies: tuple[str, ...] = (),
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 50,
    ) -> list[NewsItem]:
        params: dict[str, str | int] = {
            "function": "NEWS_SENTIMENT",
            # FX-tagged articles are rare in the general feed, so ask for the maximum.
            "limit": 1000,
            "sort": "LATEST",
            "apikey": self.api_key,
        }
        if start:
            params["time_from"] = start.astimezone(UTC).strftime("%Y%m%dT%H%M")
        if end:
            params["time_to"] = end.astimezone(UTC).strftime("%Y%m%dT%H%M")

        payload = get_json("https://www.alphavantage.co/query", params)
        if not isinstance(payload, dict) or "feed" not in payload:
            raise ProviderError(f"Unexpected Alpha Vantage response: {payload}")

        # Alpha Vantage topics are subjects such as "economy_monetary", not
        # currencies, and several filters must ALL match. So ask once without a
        # filter and read each currency's own score from `ticker_sentiment`.
        wanted = {currency.upper() for currency in currencies}
        items: list[NewsItem] = []
        for row in payload.get("feed", []):
            if not isinstance(row, dict):
                continue
            title = str(row.get("title", ""))
            summary = str(row.get("summary", ""))
            scores: dict[str, tuple[Decimal | None, str | None]] = {}
            for entry in row.get("ticker_sentiment", []):
                if not isinstance(entry, dict):
                    continue
                ticker = str(entry.get("ticker", ""))
                if not ticker.startswith("FOREX:"):
                    continue
                currency = ticker.split(":", 1)[1].upper()
                if not wanted or currency in wanted:
                    scores[currency] = (
                        _decimal(entry.get("ticker_sentiment_score")),
                        entry.get("ticker_sentiment_label"),
                    )
            if "XAU" in wanted and re.search(
                r"\b(gold|bullion|precious metals?)\b",
                f"{title} {summary}",
                re.IGNORECASE,
            ):
                scores["XAU"] = (
                    _decimal(row.get("overall_sentiment_score")),
                    row.get("overall_sentiment_label"),
                )
            for currency, (score, label) in sorted(scores.items()):
                items.append(
                    NewsItem(
                        news_id=str(row.get("url") or title),
                        timestamp=_parse_timestamp(row.get("time_published")),
                        title=title,
                        summary=summary,
                        source_name=str(row.get("source", "")),
                        url=str(row["url"]) if row.get("url") else None,
                        currencies=(currency,),
                        sentiment_label=str(label) if label else None,
                        sentiment_score=score,
                        source=self.name,
                    )
                )
        return sorted(items, key=lambda item: item.timestamp, reverse=True)

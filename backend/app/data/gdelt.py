"""Free, keyless market-news adapter backed by the GDELT DOC 2.0 API.

GDELT ArtList returns article metadata, not per-article FX sentiment. Scores are
therefore left unset; existing deterministic gold-driver rules can still inspect
relevant gold headlines without inventing sentiment values.
"""

from __future__ import annotations

from datetime import UTC, datetime
import re
import time

from app.data.base import NewsProvider
from app.data.http import ProviderError, get_json
from app.models.fundamental import NewsItem

_ENDPOINT = "https://api.gdeltproject.org/api/v2/doc/doc"
_MAX_RATE_LIMIT_RETRIES = 2
_RATE_LIMIT_WAIT_SECONDS = 5


def _fetch_gdelt(params: dict[str, str | int]) -> object:
    """Retry GDELT's documented one-request-per-five-seconds throttle."""
    for attempt in range(_MAX_RATE_LIMIT_RETRIES + 1):
        try:
            return get_json(_ENDPOINT, params)
        except ProviderError as exc:
            message = str(exc)
            is_rate_limited = "Provider HTTP 429:" in message
            is_transient_bad_response = "Provider response was not valid JSON" in message
            retryable = is_rate_limited or is_transient_bad_response
            if not retryable or attempt >= _MAX_RATE_LIMIT_RETRIES:
                raise
            time.sleep(_RATE_LIMIT_WAIT_SECONDS)
    raise AssertionError("unreachable")

_CURRENCY_TERMS: dict[str, tuple[str, ...]] = {
    "EUR": ("euro", "ECB", "European Central Bank"),
    "GBP": ("sterling", "British pound", "Bank of England", "BoE"),
    "USD": ("US dollar", "US Federal Reserve", "Federal Reserve", "Fed"),
    "JPY": ("yen", "Bank of Japan", "BOJ"),
    "CHF": ("Swiss franc", "Swiss National Bank", "SNB"),
    "CAD": ("Canadian dollar", "Bank of Canada"),
    "AUD": ("Australian dollar", "Reserve Bank of Australia", "RBA"),
    "NZD": ("New Zealand dollar", "Reserve Bank of New Zealand", "RBNZ"),
    "XAU": ("gold", "bullion", "precious metals"),
}

_CURRENCY_PATTERNS: dict[str, re.Pattern[str]] = {
    "EUR": re.compile(r"\b(euro|ECB|European Central Bank)\b", re.I),
    "GBP": re.compile(
        r"\b(sterling|British pound|Bank of England|BoE)\b", re.I
    ),
    "USD": re.compile(r"\b(US dollar|U\.S\. dollar|Federal Reserve|Fed)\b", re.I),
    "JPY": re.compile(r"\b(yen|Bank of Japan|BOJ)\b", re.I),
    "CHF": re.compile(r"\b(Swiss franc|Swiss National Bank|SNB)\b", re.I),
    "CAD": re.compile(r"\b(Canadian dollar|Bank of Canada)\b", re.I),
    "AUD": re.compile(
        r"\b(Australian dollar|Reserve Bank of Australia|RBA)\b", re.I
    ),
    "NZD": re.compile(
        r"\b(New Zealand dollar|Reserve Bank of New Zealand|RBNZ)\b", re.I
    ),
    "XAU": re.compile(r"\b(gold|bullion|precious metals?)\b", re.I),
}


def _parse_timestamp(value: object) -> datetime:
    text = str(value)
    for pattern in ("%Y%m%dT%H%M%SZ", "%Y%m%dT%H%M%S"):
        try:
            return datetime.strptime(text, pattern).replace(tzinfo=UTC)
        except ValueError:
            continue
    raise ProviderError(f"Unexpected GDELT article timestamp: {value!r}")


class GDELTNewsProvider(NewsProvider):
    """Fetch recent relevant headlines without an API key."""

    name = "gdelt"

    def get_news(
        self,
        *,
        currencies: tuple[str, ...] = (),
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 50,
    ) -> list[NewsItem]:
        wanted = tuple(dict.fromkeys(c.upper() for c in currencies))
        terms = tuple(
            dict.fromkeys(
                term
                for currency in wanted
                for term in _CURRENCY_TERMS.get(currency, ())
            )
        )
        if not terms:
            return []
        query = "(" + " OR ".join(f'"{term}"' for term in terms) + ")"
        params: dict[str, str | int] = {
            "query": query,
            "mode": "ArtList",
            "format": "json",
            "maxrecords": min(max(limit, 1), 250),
            "sort": "DateDesc",
        }
        if start is not None:
            params["startdatetime"] = start.astimezone(UTC).strftime("%Y%m%d%H%M%S")
        if end is not None:
            params["enddatetime"] = end.astimezone(UTC).strftime("%Y%m%d%H%M%S")

        payload = _fetch_gdelt(params)
        if not isinstance(payload, dict) or not isinstance(payload.get("articles"), list):
            raise ProviderError(f"Unexpected GDELT response: {payload}")

        items: list[NewsItem] = []
        for row in payload["articles"]:
            if not isinstance(row, dict) or not row.get("title"):
                continue
            title = str(row["title"]).strip()
            timestamp = _parse_timestamp(row.get("seendate"))
            if start is not None and timestamp < start.astimezone(UTC):
                continue
            if end is not None and timestamp > end.astimezone(UTC):
                continue
            matched = tuple(
                currency
                for currency in wanted
                if currency in _CURRENCY_PATTERNS
                and _CURRENCY_PATTERNS[currency].search(title)
            )
            if not matched:
                continue
            url = str(row["url"]) if row.get("url") else None
            items.append(
                NewsItem(
                    news_id=url or f"{timestamp.isoformat()}:{title}",
                    timestamp=timestamp,
                    title=title,
                    summary="",
                    source_name=str(row.get("domain") or "GDELT-indexed source"),
                    url=url,
                    currencies=matched,
                    sentiment_label=None,
                    sentiment_score=None,
                    source=self.name,
                )
            )
        return sorted(items, key=lambda item: item.timestamp, reverse=True)

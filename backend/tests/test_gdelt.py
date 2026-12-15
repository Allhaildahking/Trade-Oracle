from datetime import UTC, datetime

import pytest

import app.data.gdelt as gdelt_module
from app.data.gdelt import GDELTNewsProvider
from app.data.http import ProviderError


def test_gdelt_parses_relevant_gold_headlines_without_inventing_sentiment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = {}

    def fake_get_json(url, params):
        captured.update(params)
        return {
            "articles": [
                {
                    "url": "https://example.com/gold",
                    "seendate": "20261215T170000Z",
                    "title": "Central banks increase gold purchases",
                    "domain": "example.com",
                },
                {
                    "url": "https://example.com/tech",
                    "seendate": "20261215T160000Z",
                    "title": "Technology shares rally",
                    "domain": "example.com",
                },
            ]
        }

    monkeypatch.setattr(gdelt_module, "get_json", fake_get_json)
    items = GDELTNewsProvider().get_news(
        currencies=("XAU", "USD"),
        start=datetime(2026, 12, 15, tzinfo=UTC),
        end=datetime(2026, 12, 16, tzinfo=UTC),
        limit=100,
    )

    assert captured["mode"] == "ArtList"
    assert captured["format"] == "json"
    assert "apikey" not in captured
    assert len(items) == 1
    assert items[0].currencies == ("XAU",)
    assert items[0].sentiment_score is None
    assert items[0].source == "gdelt"


def test_gdelt_rejects_unexpected_provider_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(gdelt_module, "get_json", lambda *args, **kwargs: {"error": "busy"})

    with pytest.raises(ProviderError, match="Unexpected GDELT response"):
        GDELTNewsProvider().get_news(currencies=("USD",))

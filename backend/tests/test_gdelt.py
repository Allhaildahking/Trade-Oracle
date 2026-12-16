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



def test_gdelt_retries_rate_limit_after_five_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    waits: list[int] = []

    def fake_get_json(url, params):
        nonlocal calls
        calls += 1
        if calls < 3:
            raise ProviderError("Provider HTTP 429: rate limit")
        return {"articles": []}

    monkeypatch.setattr(gdelt_module, "get_json", fake_get_json)
    monkeypatch.setattr(gdelt_module.time, "sleep", waits.append)

    assert GDELTNewsProvider().get_news(currencies=("USD",)) == []
    assert calls == 3
    assert waits == [5, 5]


def test_gdelt_stops_after_bounded_rate_limit_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def always_limited(url, params):
        nonlocal calls
        calls += 1
        raise ProviderError("Provider HTTP 429: rate limit")

    monkeypatch.setattr(gdelt_module, "get_json", always_limited)
    monkeypatch.setattr(gdelt_module.time, "sleep", lambda seconds: None)

    with pytest.raises(ProviderError, match="HTTP 429"):
        GDELTNewsProvider().get_news(currencies=("USD",))
    assert calls == 3


def test_gdelt_retries_transient_non_json_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    waits: list[int] = []

    def flaky_response(url, params):
        nonlocal calls
        calls += 1
        if calls < 3:
            raise ProviderError(
                "Provider response was not valid JSON (text/html): "
                "Expecting value; body preview='<html>temporary gateway error</html>'"
            )
        return {"articles": []}

    monkeypatch.setattr(gdelt_module, "get_json", flaky_response)
    monkeypatch.setattr(gdelt_module.time, "sleep", waits.append)

    assert GDELTNewsProvider().get_news(currencies=("USD",)) == []
    assert calls == 3
    assert waits == [5, 5]


def test_gdelt_keeps_failing_closed_after_non_json_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def broken_response(url, params):
        nonlocal calls
        calls += 1
        raise ProviderError(
            "Provider response was not valid JSON (text/html): "
            "Expecting value; body preview='<html>upstream error</html>'"
        )

    monkeypatch.setattr(gdelt_module, "get_json", broken_response)
    monkeypatch.setattr(gdelt_module.time, "sleep", lambda seconds: None)

    with pytest.raises(ProviderError, match="not valid JSON"):
        GDELTNewsProvider().get_news(currencies=("USD",))
    assert calls == 3

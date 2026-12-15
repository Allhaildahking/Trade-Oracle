from datetime import timedelta

import pytest

from app.data.cache import CachedNewsProvider
from app.data.http import ProviderError


class FlakyNews:
    name = "flaky"

    def __init__(self) -> None:
        self.calls = 0

    def get_news(self, **kwargs):
        self.calls += 1
        if self.calls == 1:
            raise ProviderError("temporary outage")
        return []


def test_cached_news_retries_failure_after_error_cooldown() -> None:
    inner = FlakyNews()
    provider = CachedNewsProvider(
        inner,
        ttl=timedelta(hours=3),
        error_ttl=timedelta(0),
    )

    with pytest.raises(ProviderError, match="temporary outage"):
        provider.get_news(currencies=("USD",))

    assert provider.get_news(currencies=("USD",)) == []
    assert inner.calls == 2

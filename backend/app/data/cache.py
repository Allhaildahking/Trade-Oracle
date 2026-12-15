"""Time-based cache so news requests stay inside free-plan daily limits."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.data.base import NewsProvider
from app.data.http import ProviderError


class CachedNewsProvider(NewsProvider):
    name = "cached_news"

    def __init__(self, inner: NewsProvider, *, ttl: timedelta = timedelta(hours=1)) -> None:
        self.inner = inner
        self.ttl = ttl
        self._key: tuple | None = None
        self._at: datetime | None = None
        self._items: list = []
        self._error: ProviderError | None = None

    def get_news(self, *, currencies=(), start=None, end=None, limit=50):
        now = datetime.now(UTC)
        key = (tuple(currencies), limit)
        if self._key != key or self._at is None or now - self._at >= self.ttl:
            self._key, self._at, self._error = key, now, None
            try:
                self._items = self.inner.get_news(
                    currencies=currencies, start=start, end=end, limit=limit
                )
            except ProviderError as exc:
                self._error = exc
        # Failures are cached too, so a rate limit is not hammered.
        if self._error is not None:
            raise self._error
        return list(self._items)

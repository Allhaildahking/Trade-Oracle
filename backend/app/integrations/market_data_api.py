"""Authenticated, bounded market-data reads through Vibe-Trading loaders."""
# ruff: noqa: E501, I001, B008
from __future__ import annotations

from datetime import date
import math
from typing import Any, Literal
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth import authenticate
from app.core.config import settings

router = APIRouter(prefix="/api/v1/research/market-data", tags=["quant research"])

class MarketDataRequest(BaseModel):
    market: Literal["us_equity", "crypto", "forex", "hk_equity", "a_share", "india_equity", "kr_equity"]
    symbols: list[str] = Field(min_length=2, max_length=20)
    start_date: str
    end_date: str
    source: str = Field(default="auto", pattern=r"^(auto|yahoo|yfinance|sina|eastmoney|tencent|baostock|akshare|tushare|binance|okx|ccxt|pykrx)$")


@router.post("")
def fetch_market_data(
    body: MarketDataRequest,
    user: dict[str, str] = Depends(authenticate),
) -> dict[str, Any]:
    """Fetch bounded daily OHLCV data using Vibe-Trading's actual loader registry."""
    if not settings.vibe_trading_enabled:
        raise HTTPException(503, "Enable VIBE_TRADING_ENABLED to use Vibe-Trading market data.")
    if len(set(body.symbols)) != len(body.symbols) or not all(
        re.fullmatch(r"[A-Za-z0-9.^=_:/-]{1,32}", symbol) for symbol in body.symbols
    ):
        raise HTTPException(422, "Symbols must be distinct and use supported ticker characters.")
    try:
        start = date.fromisoformat(body.start_date)
        end = date.fromisoformat(body.end_date)
    except ValueError as exc:
        raise HTTPException(422, "Dates must use YYYY-MM-DD.") from exc
    if start >= end or (end - start).days > 3653:
        raise HTTPException(422, "Date range must be ordered and no longer than ten years.")

    try:
        from backtest.loaders.registry import FALLBACK_CHAINS, LOADER_REGISTRY, _ensure_registered

        _ensure_registered()
        if body.source == "auto":
            provider_chain = FALLBACK_CHAINS.get(body.market, [])
        else:
            loader_cls = LOADER_REGISTRY.get(body.source)
            if loader_cls is None or body.market not in loader_cls.markets:
                raise HTTPException(422, "Selected provider does not support the requested market.")
            provider_chain = [body.source]

        frames: dict[str, Any] = {}
        provider_by_symbol: dict[str, str] = {}
        attempted: list[str] = []
        for provider_name in provider_chain:
            loader_cls = LOADER_REGISTRY.get(provider_name)
            if loader_cls is None or body.market not in loader_cls.markets:
                continue
            try:
                loader = loader_cls()
                if not loader.is_available():
                    continue
                pending_symbols = [symbol for symbol in body.symbols if symbol not in frames]
                if not pending_symbols:
                    break
                attempted.append(provider_name)
                fetched = loader.fetch(
                    pending_symbols,
                    body.start_date,
                    body.end_date,
                    interval="1D",
                    fields=["open", "high", "low", "close", "volume"],
                )
                for symbol in pending_symbols:
                    frame = fetched.get(symbol)
                    if frame is not None and not frame.empty:
                        frames[symbol] = frame
                        provider_by_symbol[symbol] = loader.name
            except Exception:
                if body.source != "auto":
                    raise
                continue
        if not frames:
            raise HTTPException(
                502,
                "No configured Vibe-Trading provider returned usable data for the requested symbols.",
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, f"Vibe-Trading market-data request failed: {type(exc).__name__}.") from exc

    data: dict[str, list[dict[str, Any]]] = {}
    missing: list[str] = []
    total_bars = 0
    for symbol in body.symbols:
        frame = frames.get(symbol)
        if frame is None or frame.empty:
            missing.append(symbol)
            continue
        if len(frame) > 5000:
            raise HTTPException(413, f"{symbol} returned more than 5,000 daily bars.")
        frame = frame.sort_index()
        records: list[dict[str, Any]] = []
        for timestamp, row in frame.iterrows():
            try:
                values = {
                    key: float(row[key])
                    for key in ("open", "high", "low", "close", "volume")
                }
                if not all(math.isfinite(value) for value in values.values()):
                    continue
                stamp = timestamp.isoformat() if hasattr(timestamp, "isoformat") else str(timestamp)
                records.append({"date": stamp, **values})
            except (KeyError, TypeError, ValueError):
                continue
        if records:
            data[symbol] = records
            total_bars += len(records)
        else:
            missing.append(symbol)
    if total_bars > 50000:
        raise HTTPException(413, "Market-data response is limited to 50,000 OHLCV bars.")
    if len(data) < 2:
        raise HTTPException(422, "The selected provider returned fewer than two usable symbols.")
    return {
        "provider": "+".join(dict.fromkeys(provider_by_symbol.values())),
        "provider_by_symbol": provider_by_symbol,
        "attempted_providers": attempted,
        "market": body.market,
        "interval": "1D",
        "start_date": body.start_date,
        "end_date": body.end_date,
        "bar_count": total_bars,
        "missing_symbols": missing,
        "data": data,
    }

"""Install-time smoke checks for the pinned upstream Vibe-Trading runtime."""
# ruff: noqa: E501, I001
from __future__ import annotations

import argparse
import importlib.metadata
import importlib.util
import json
import subprocess
import sys
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider-smoke", action="store_true")
    args = parser.parse_args()

    version = importlib.metadata.version("vibe-trading-ai")
    if version != "0.1.21":
        raise SystemExit(f"Expected vibe-trading-ai 0.1.21, found {version}")

    from src.factors.registry import get_default_registry
    src_spec = importlib.util.find_spec("src")
    if src_spec is None or not src_spec.submodule_search_locations:
        raise SystemExit("Vibe-Trading src package is not installed.")
    source = Path(next(iter(src_spec.submodule_search_locations))) / "skills" / "multi-factor" / "zoo_signal_engine.py"
    spec = importlib.util.spec_from_file_location("trade_oracle_vibe_zoo_signal_engine", source)
    if spec is None or spec.loader is None:
        raise SystemExit("Upstream Alpha Zoo factor engine source is missing.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    if not callable(getattr(module.ZooSignalEngine, "from_zoo", None)):
        raise SystemExit("Upstream ZooSignalEngine.from_zoo API is unavailable.")
    registry = get_default_registry()
    ids = registry.list()
    health = registry.health()
    if len(ids) < 400:
        raise SystemExit(f"Alpha Zoo registry unexpectedly small: {len(ids)} factors")
    if not isinstance(health, dict) or health.get("failed", 0):
        raise SystemExit(f"Alpha Zoo registry health failed: {health}")

    import numpy as np
    import pandas as pd

    # Exercise one real bundled factor formula and the upstream optimizer with
    # a deterministic synthetic cross-section. No market data or LLM key is
    # needed for this engine-level integration check.
    dates = pd.date_range("2025-01-01", periods=120, freq="B")
    symbols = ["AAA", "BBB", "CCC", "DDD", "EEE", "FFF"]
    panel = {}
    for column in ("open", "high", "low", "close", "volume"):
        panel[column] = pd.DataFrame(index=dates, columns=symbols, dtype=float)
    step = np.arange(len(dates), dtype=float)
    for index, symbol in enumerate(symbols):
        close = 40.0 + index * 7.0 + step * (0.08 + index * 0.015) + np.sin(step / (5 + index)) * (1 + index * 0.2)
        opened = close * (1.0 + 0.001 * np.cos(step / (3 + index)))
        panel["close"][symbol] = close
        panel["open"][symbol] = opened
        panel["high"][symbol] = np.maximum(opened, close) * 1.01
        panel["low"][symbol] = np.minimum(opened, close) * 0.99
        panel["volume"][symbol] = 100000.0 + step * (index + 1) * 100.0

    factor_result = None
    factor_id = None
    for candidate in ids:
        meta = registry.get(candidate).meta or {}
        required = set(meta.get("columns_required", []))
        if not required.issubset(panel) or meta.get("extras_required") or meta.get("requires_sector"):
            continue
        if int(meta.get("min_warmup_bars") or 0) > len(dates):
            continue
        try:
            candidate_result = module.ZooSignalEngine.from_zoo([candidate]).compute_signal(panel)
            if candidate_result.notna().any().any():
                factor_id = candidate
                factor_result = candidate_result
                break
        except Exception:
            continue
    if factor_result is None or factor_id is None:
        raise SystemExit("No bundled OHLCV-only Alpha Zoo factor completed a synthetic compute.")

    from backtest.optimizers.equal_volatility import EqualVolatilityOptimizer
    rank = factor_result.rank(axis=1, method="first", ascending=False)
    positions = pd.DataFrame(0.0, index=dates, columns=symbols)
    positions = positions.mask((rank <= 2) & factor_result.notna(), 1.0)
    optimized = EqualVolatilityOptimizer(lookback=20).optimize(
        panel["close"].pct_change(), positions, dates
    )
    if not np.isfinite(optimized.to_numpy(dtype=float)).all():
        raise SystemExit("Upstream equal-volatility optimizer returned non-finite allocations.")

    command = ["vibe-trading", "alpha", "list", "--json", "--limit", "5"]
    completed = subprocess.run(
        command, stdin=subprocess.DEVNULL, capture_output=True, text=True,
        timeout=60, check=False, shell=False,
    )
    if completed.returncode:
        raise SystemExit(f"Vibe CLI Alpha Zoo smoke failed: {completed.stderr[-2000:]}")
    if not completed.stdout.strip():
        raise SystemExit("Vibe CLI returned an empty Alpha Zoo listing.")

    result = {
        "package": "vibe-trading-ai",
        "version": version,
        "alpha_count": len(ids),
        "registry_health": health,
        "cli_alpha_list": "passed",
        "factor_engine": {"alpha_id": factor_id, "valid_scores": int(factor_result.notna().sum().sum())},
        "equal_volatility_optimizer": "passed",
        "provider_smoke": "not_requested",
    }

    if args.provider_smoke:
        # Yahoo is a free, no-key US-equity fallback. This verifies an actual
        # provider response, not merely that the adapter imports.
        from backtest.loaders import yahoo_client
        end = int(time.time())
        start = end - 14 * 24 * 60 * 60
        bars, currency = yahoo_client.get_chart(
            "AAPL.US", interval="1d", period1=start, period2=end
        )
        if not bars or currency != "USD":
            raise SystemExit("Yahoo provider returned no AAPL.US bars or unexpected currency.")
        result["provider_smoke"] = {
            "source": "yahoo",
            "symbol": "AAPL.US",
            "currency": currency,
            "bars": len(bars),
        }

    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# Vibe-Trading runtime and factor portfolios

The optional runtime is pinned to **vibe-trading-ai 0.1.21**. Its upstream
capabilities include the Alpha Zoo registry, factor-composition engine,
cross-sectional portfolio optimizers, chronological backtesting, walk-forward
validation, paper-ledger reconciliation, options-chain tools and multiple
market-data providers. See the upstream
[repository](https://github.com/HKUDS/Vibe-Trading) and
[research guide](https://github.com/HKUDS/Vibe-Trading/blob/main/guides/research.md).

## Verify the installed runtime

Run:

```bash
python -m pip install -e ".[dev,vibe-trading]"
python scripts/verify_vibe_runtime.py
python scripts/verify_vibe_runtime.py --provider-smoke
```

For the authenticated API and workspace UI, also set `VIBE_TRADING_ENABLED=true` and restart Trade Oracle.

The smoke test checks the installed package version, actual bundled Alpha Zoo
registry, CLI command and (when requested) a live no-key Yahoo Finance data
response. A successful registry check is not proof that every optional provider
is configured. Provider-specific credentials and access must be checked
separately in the deployment environment.

The GitHub Actions workflow **Vibe-Trading runtime verification** can be
started manually. It installs the pinned upstream package and runs the same
checks. Its market-data step can be disabled if outbound provider access is
unavailable.

## Fetch provider market data

Authenticated endpoint:

`POST /api/v1/research/market-data`

The workspace can fetch daily OHLCV directly through Vibe-Trading's loader
registry. Choose a supported market, symbols, date range and either
`source=auto` (the upstream market-specific fallback chain) or an explicit
provider. The API returns the selected provider name, missing symbols and a
bounded JSON panel that can be passed straight into the factor-portfolio
builder. It is limited to 20 symbols, ten years, 5,000 bars per symbol and
50,000 bars per response. Only daily OHLCV is exposed in this first version.

The free Yahoo Finance route is tested by the optional live-provider smoke
check. Other providers may require provider credentials or a local terminal;
configure those only as deployment secrets or in the dedicated Vibe runtime,
never by pasting them into chat.

## Build a factor portfolio

Authenticated endpoint:

`POST /api/v1/research/factor-portfolios`

The request supplies distinct Alpha Zoo factor IDs, a cross-sectional
universe of at least two instruments, and 30–5,000 OHLCV bars per instrument.
The service imports Vibe-Trading's documented
`ZooSignalEngine.from_zoo(...).compute_signal(...)` implementation, computes
the latest available cross-sectional composite, selects the requested long
and optional short names, applies a per-name cap, and persists the result as a
user-owned research artifact. It does not submit orders.

Example shape:

```json
{
  "factor_ids": ["gtja191_171", "gtja191_111", "gtja191_163"],
  "long_count": 5,
  "short_count": 0,
  "max_weight": 0.2,
  "standardize": true,
  "optimizer": "equal_volatility",
  "data": {
    "AAPL.US": [
      {"date": "2026-01-02", "open": 100, "high": 102, "low": 99, "close": 101, "volume": 1000000}
    ],
    "MSFT.US": [
      {"date": "2026-01-02", "open": 200, "high": 202, "low": 199, "close": 201, "volume": 900000}
    ]
  }
}
```

The example is a schema illustration only; a real request needs at least 30
valid bars per instrument and factors whose required columns are present.
By default, the upstream equal-volatility optimizer sizes each side from
strictly prior returns (a maximum 60-bar lookback); set `optimizer=none` for
equal-weight targets. Long-only uses a 100% gross budget; long/short allocates
50% gross to each side. The per-name cap may leave residual cash.
No fees, slippage, borrow costs or market impact are included. This is a
construction snapshot, not a backtest or evidence of profitability.

## Security and data boundaries

- Factor IDs are validated and loaded only from the installed, bundled registry.
- The endpoint accepts bounded JSON OHLCV panels, rejects duplicate timestamps
  and non-finite values, and stores outputs under the authenticated user's ID.
- It never executes generated strategy code, starts broker connectors, or places
  paper/live orders.
- Do not treat ordinary historical OHLCV as point-in-time fundamentals. Any
  factor that needs fundamental or valuation fields must be supplied with
  point-in-time-safe inputs; missing factor inputs fail closed.
- Run a chronological backtest with realistic costs and an untouched
  out-of-sample period before using a target portfolio in paper trading.

## Provider credentials

The Vibe-Trading package has free no-key routes for several markets, including
Yahoo Finance for US equities and OKX/Binance routes for crypto. Some providers
need separate credentials or local infrastructure (for example, Tushare,
FMP/Finnhub, MT5 or broker connectors). Do not copy Trade Oracle broker or LLM
secrets into the Vibe runtime environment. Configure only the specific
read-only provider credentials required by the selected market, in a dedicated
secret store and isolated runtime.

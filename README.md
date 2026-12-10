# Trade Oracle

A Python-based forex market-analysis engine with a deterministic trade-validation pipeline.

Trade Oracle combines multi-timeframe price analysis, market structure, liquidity conditions, fundamental context, and risk checks to assess trade candidates. It produces analysis and reports; it can optionally place orders on an MT5 **demo** account (see [Demo setup](docs/demo-trading-setup.md)); it never trades real-money accounts.

## Current status

Trade Oracle is a development-stage analytical engine. It has provider adapters, a six-instrument scan, Telegram reporting components, and a test suite. It is not a production trading service.

The repository does not include a user-facing web application or verified live-performance results. Demo order placement is untested against a live MT5 terminal. A passing test suite does not establish profitability.

## Analysis pipeline

1. Collect market candles and quotes across 4H, 1H, 15M, and 5M timeframes.
2. Build fundamental context from available calendar and news data.
3. Assess market structure, liquidity sweeps, displacement, and break-and-retest conditions.
4. Check lower-timeframe confirmation.
5. Construct a proposed trade and apply risk and validity checks.
6. Return a decision such as `TRADE`, `WATCH`, `WAIT`, `NO_TRADE`, or `BLOCKED`.

A no-trade result is valid. The engine should not force a setup when its conditions are not met.

## Instruments

The default scan covers EURUSD, GBPUSD, USDJPY, USDCHF, XAUUSD, and a sixth instrument selected from USDCAD, AUDUSD, or NZDUSD according to the configured rotation process.

## Data providers

The default live runner uses:
- **Twelve Data** for candles and quotes.
- **Finance calendar adapter** for scheduled economic events.
- **Alpha Vantage** for market news and sentiment.

Additional adapters are available for FRED, Trading Economics, and Groq. They are not all part of the default analysis path. See [Data providers](docs/data-providers.md) for details and environment variables.

## Setup

Requires Python 3.13 or newer.

```bash
git clone https://github.com/Allhaildahking/Trade-Oracle.git
cd Trade-Oracle
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
```

On Windows PowerShell, activate the environment with:

```powershell
.venv\Scripts\Activate.ps1
```

Copy `.env.example` to `.env` and add the provider credentials you intend to use. Never commit real credentials.

## Checks

Run the test suite and linter from the repository root:

```bash
pytest
ruff check .
```

## Repository layout

| Path | Purpose |
|---|---|
| `backend/app/analysis/` | Analysis, decision, trade construction, and reporting logic |
| `backend/app/data/` | Market-data and external-provider adapters |
| `backend/app/models/` | Typed data models |
| `backend/app/delivery/` | Telegram delivery |
| `backend/app/backtesting/` | Technical-only historical adapter for diagnostics |
| `backend/tests/` | Automated tests |
| `calendar/` | Economic-calendar feed used by the project |
| `docs/` | Technical and provider documentation |

## Important limitations

- No broker connection or order execution.
- No user-facing frontend.
- No independently verified profitability or live track record.
- Historical diagnostics do not reproduce the full live decision pipeline, including fundamental and news filters.
- Data availability, provider limits, and third-party service terms affect operation.

Trade Oracle is a research and analysis tool, not financial advice. Any live use requires independent validation, realistic execution-cost testing, and risk controls.

---

Maintained by [Allhaildahking](https://github.com/Allhaildahking).
For 
Software Gap
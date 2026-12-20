# Trade Oracle

A Python-based forex market-analysis engine with a deterministic trade-validation pipeline.

Trade Oracle combines multi-timeframe price analysis, market structure, liquidity conditions, fundamental context, and risk checks to assess trade candidates. It can produce analysis and reports and includes an optional **MT5 demo-only execution path**.

## Current status

Trade Oracle is a development-stage analytical engine, not a production trading service. It has provider adapters, a six-instrument scan, Telegram reporting components, historical diagnostic tools, and a demo-only MT5 execution implementation.

The MT5 execution path has automated tests but has **not yet been validated against a connected broker terminal**. A passing test suite does not establish execution reliability or profitability.

The authenticated API and unified workspace UI are now part of `main`, with tenant-scoped PostgreSQL persistence when hosted and SQLite for local development. It stores research projects/artifacts, journals, backtest runs, paper accounts/orders, portfolio/options snapshots and Vibe research jobs. It now includes a factor-portfolio construction endpoint backed by Vibe-Trading's Alpha Zoo composite signal engine, plus a real-runtime installation/registry/CLI/provider smoke-test workflow. The Research workspace now freezes cost-aware factor strategies and runs next-open walk-forward validation with hashed data/config manifests, non-relaxable paper-readiness gates and an explicit paper-promotion step. Paper trading includes manual tickets with a 1% stop-distance risk cap plus a separate frozen-factor strategy ledger with account attachment, causal next-open simulated rebalances, and cost/volume caps (daily bars are submitted by the authenticated client; no broker or live execution); portfolio exposure and Black-Scholes-Merton options analytics are available; Groq-backed research specialists are restricted to writing reports. Automated factor-strategy fills are simulated only; background market polling, full broker reconciliation and live options-chain ingestion remain outstanding. There is no independently verified live-performance record.

## Vibe-Trading integration

The Vibe-Trading research integration has been merged into `main`. It keeps Trade Oracle's deterministic analysis and demo-only execution safeguards while adding Vibe-Trading's quantitative research, backtesting, Alpha Zoo factors, paper portfolio, options and research-project capabilities.

The optional dependency is pinned to the reviewed upstream release:

\`\`\`powershell
python -m pip install -e ".[dev,vibe-trading]"
\`\`\`

The adapter is disabled by default. Set \`VIBE_TRADING_ENABLED=true\` to enable
its research-only command boundary. Broker execution, the upstream API server,
and MCP server are not exposed through this adapter. See
[Integration architecture](docs/vibe-trading-integration.md).

## Frontend

The authenticated workspace is served by the FastAPI application. Start it with \`uvicorn app.main:app --app-dir backend --env-file .env\` after installing \`.[dev]\`. It includes account registration/login and persistent research, journal, paper-account and portfolio/options snapshot records. It does not submit broker orders. See [Platform API](docs/platform-api.md).

## Analysis pipeline

1. Collect market candles and quotes across 4H, 1H, 15M, and 5M timeframes.
2. Build fundamental context from available calendar and news data.
3. Assess market structure, liquidity sweeps, displacement, and break-and-retest conditions.
4. Check lower-timeframe confirmation.
5. Construct a proposed trade and apply risk and validity checks.
6. Return a decision such as \`TRADE\`, \`WATCH\`, \`WAIT\`, \`NO_TRADE\`, or \`BLOCKED\`.

A no-trade result is valid. The engine should not force a setup when its conditions are not met.

## Instruments

The default scan covers EURUSD, GBPUSD, USDJPY, USDCHF, XAUUSD, and a sixth instrument selected from USDCAD, AUDUSD, or NZDUSD according to the configured rotation process.

## Data providers

The default live runner uses:
- **Twelve Data** for candles and quotes.
- **Finance calendar adapter** for scheduled economic events.
- **GDELT DOC 2.0** for free, keyless market-news headlines. GDELT article lists do not provide per-article FX sentiment scores; no sentiment is fabricated.

Additional adapters are available for FRED, Trading Economics, and Groq. They are not all part of the default analysis path. See [Data providers](docs/data-providers.md) for details and environment variables.

## Demo trading (MT5 / Windows)

The optional demo trader connects to an already logged-in MetaTrader 5 desktop terminal on Windows. It uses broker-reported symbol specifications for position sizing, applies a fail-closed execution gate, records actions in a local journal, and supports an emergency stop.

Start with the read-only account and symbol diagnostic:

\`\`\`powershell
python scripts/check_mt5_demo.py
\`\`\`

Then run the trader in dry-run mode first:

\`\`\`powershell
python scripts/run_demo_trader.py --once
\`\`\`

Only after reviewing the diagnostics and dry-run output should demo order submission be enabled:

\`\`\`powershell
python scripts/run_demo_trader.py --demo-orders --once
\`\`\`

See [Demo trading setup](docs/demo-trading-setup.md). The execution adapter is demo-only; do not add live-account execution. Never enter or store MT5 passwords in Trade Oracle configuration, source files, journals, or chat.

## Setup

Requires Python 3.13 or newer.

\`\`\`powershell
git clone https://github.com/Allhaildahking/Trade-Oracle.git
cd Trade-Oracle
python -m venv .venv
.venv\\Scripts\\Activate.ps1
python -m pip install -e ".[dev]"
\`\`\`

For the MT5 demo integration on Windows, install the optional dependency group:

\`\`\`powershell
python -m pip install -e ".[dev,mt5]"
\`\`\`

Copy \`.env.example\` to \`.env\` and add only the provider credentials you need. The GDELT news adapter requires no API key. Set \`MT5_SYMBOL_MAP=XAUUSD=XAUUSDmicro\` for the Deriv gold symbol confirmed in the current demo setup. Never commit real credentials.

## Checks

Run from the repository root:

\`\`\`powershell
ruff check .
pytest
\`\`\`

## Repository layout

| Path | Purpose |
|---|---|
| \`backend/app/analysis/\` | Analysis, decision, trade construction, and reporting logic |
| \`backend/app/data/\` | Market-data and external-provider adapters |
| \`backend/app/models/\` | Typed data models |
| \`backend/app/delivery/\` | Telegram delivery |
| \`backend/app/execution/\` | MT5 demo broker, execution gate, sizing, journal, and auto trader |
| \`backend/app/backtesting/\` | Historical diagnostics and backtesting |
| \`backend/tests/\` | Automated tests |
| \`calendar/\` | Economic-calendar feed used by the project |
| \`docs/\` | Technical and provider documentation |
| \`scripts/\` | Local diagnostics and runner commands |

## Important limitations

- Demo order placement has not yet been verified against a connected MT5 terminal.
- Multi-user broker connections are not implemented; the web app uses private research accounts and simulated paper orders only.
- No independently verified profitability or live track record exists.
- Backtest quality depends on accurate historical candles, timestamped point-in-time PairBias history and economic-event known-at timestamps; incomplete history can invalidate results.
- Data availability, provider limits, broker contract specifications, and third-party service terms affect operation.

Trade Oracle is a research and analysis tool, not financial advice. Any live use would require independent validation, realistic execution-cost testing, and risk controls. The current execution implementation is intentionally restricted to demo accounts.

---

Maintained by [Allhaildahking](https://github.com/Allhaildahking).

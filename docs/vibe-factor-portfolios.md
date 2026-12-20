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

## Freeze and cost-aware walk-forward validation

Authenticated endpoint:

`POST /api/v1/research/factor-strategies`

This is a separate validation step after constructing a research portfolio. It
accepts the fixed Alpha Zoo factor IDs and weights, portfolio selection and
optimizer rules, aligned daily OHLCV, expanding warm-up length, non-overlapping
out-of-sample fold lengths, rebalance cadence, starting capital, a complete
cost model and explicit acceptance gates.

The evaluator does not search for or tune factor parameters. It holds the
strategy definition fixed, recomputes each factor signal using only data
available through that signal date, and sizes the portfolio using the
upstream equal-volatility optimizer's strictly prior return window. A signal
formed after a daily close is filled at the next session open; measured returns
run next-open to following-open. This avoids assuming that a strategy can see
the closing price and still fill at that same close.

### Frozen execution-cost model

Every rebalance charges costs on the absolute change in signed portfolio
weights (a long-to-short reversal therefore pays for both closing and opening):

- Commission, spread and slippage: configured basis points per side.
- Market impact: configured maximum basis points per side, scaled by the
  square root of estimated participation relative to the configured cap.
- Liquidity: estimated order participation uses prior-session close × volume.
  A trade above the maximum participation percentage rejects the run; it is
  not silently assumed to fill.
- Short borrow: annual borrow basis points accrued daily on short exposure.

Defaults are non-zero: 2 bps commission, 3 bps spread, 5 bps slippage, 10 bps
market impact, 300 bps annual borrow and a 1% maximum participation rate.
They are assumptions, not broker quotes. The manifest stores the exact
assumptions and the report separates each cost component. Borrow availability,
locate fees, dividends, corporate-action cash flows, taxes and FX conversion are
not simulated. Raw price series need split handling before they can be trusted.

### Validation design and gates

Default validation uses 252 warm-up bars followed by three sequential
63-session test folds, rebalancing every five sessions and annualizing daily
returns on 252 bars per year. Set 365 for seven-day markets such as crypto. The strategy is
reinitialized to cash at the start of each fold. The benchmark is an
equal-weight buy-and-hold universe, gross of costs and reinitialized per fold.

The acceptance gates are deliberately not relaxable below the platform floor;
a caller may only make them stricter. Historical universe membership must be
attested as point-in-time correct (not merely today's surviving constituents),
and the attestation is frozen in the manifest. The default acceptance gates require:
- Net out-of-sample return ≥ 0%.
- Annualized out-of-sample Sharpe ≥ 0.5.
- Maximum out-of-sample drawdown ≤ 25%.
- Daily-return profit factor ≥ 1.05.
- At least 60% of test folds with positive net returns.

The manifest also records the base currency and whether the source bars are raw
or split-adjusted (dividends are not included). The caller must attest that all
symbols and dollar-volume inputs use the same declared currency; this service
does not convert FX. The report includes each fold's date range and metrics, net returns, CAGR,
Sharpe, drawdown, profit factor, positive-day ratio, benchmark comparison,
turnover, rebalance count, cost breakdown, and gate-by-gate pass/fail. Passing
these configurable gates means only that the frozen strategy met these
predeclared historical criteria. It is not evidence of future profitability.

### Immutable manifest and paper promotion

A successful run creates an immutable strategy manifest containing the
strategy rules, optimizer, rebalance cadence, all cost assumptions, fold
design, acceptance gates, universe, date calendar, Vibe-Trading runtime
version, engine revision, and SHA-256 hashes for the exact normalized OHLCV
dataset and validation report. The dataset itself is retained with the
manifest. Read endpoints recalculate the hashes; a mismatch blocks paper
promotion.

Endpoints:

- `GET /api/v1/research/factor-strategies` — list frozen strategies.
- `GET /api/v1/research/factor-strategies/{id}` — inspect manifest, validation
  evidence and integrity status.
- `POST /api/v1/research/factor-strategies/{id}/promote-to-paper` — create a
  paper-strategy record only when every frozen gate passes and all hashes
  verify.
- `GET /api/v1/paper/strategies` — list paper-ready strategy records.

Promotion is a deliberate, separate action. It creates no orders and does not
enable broker execution. A promoted strategy can then be attached to one
same-currency paper account with `POST /api/v1/paper/strategies/{id}/account`.
The attachment seeds a separate strategy ledger from that account's starting
balance; it does not take over the account's manual paper orders.

Submit new daily OHLCV bars for every frozen universe symbol to
`POST /api/v1/paper/strategies/{id}/monitor`. The service merges those bars with
the frozen history, rejects stale/duplicate dates, and processes each new date
chronologically. For each rebalance date, it computes factor scores using data
through the previous close, then simulates the rebalance at the current session
open. It marks positions at the current close, charges the frozen commission,
spread, slippage, volume-scaled impact and daily short-borrow assumptions, and
rejects orders above the prior-session volume participation cap. Gross target
exposure is capped at 1.0x. The current state and latest 200 fills are available
from `GET /api/v1/paper/strategies/{id}/monitor`.

The automated strategy ledger is separate from manual paper orders because
factor portfolios do not define stop-loss or take-profit levels. It therefore
does not pretend to satisfy the manual ticket's 1% stop-distance risk rule.
There is no live quote polling or background scheduler in this integration:
the authenticated client must submit new daily bars. It does not connect to a
broker, route orders, or authorize live execution. These are simulated fills
only, and they are not evidence of executable liquidity or profitability.

This implementation is a causal, cost-aware strategy replay. It is not the
upstream Vibe-Trading `walk_forward_analysis` helper, which summarizes windows
from an already completed backtest rather than independently executing a
frozen strategy through new chronological folds.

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

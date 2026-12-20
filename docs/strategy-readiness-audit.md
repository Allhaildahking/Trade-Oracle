# Frozen strategy readiness audit

Audit target: `integration/vibe-trading-platform` at `a87a24e826260da708b1a026884c8ad0d6891f13`.

## Evidence verified

- The frozen manifest stores strategy rules, factor IDs and weights, optimizer, rebalance cadence, execution-cost assumptions, walk-forward design, acceptance gates, universe, calendar, runtime version, engine revision, dataset SHA-256 and validation-report SHA-256.
- Manifest reads recalculate the manifest, dataset and validation hashes. Promotion and paper monitoring fail closed when integrity checks fail.
- Validation is chronological: expanding warm-up, sequential non-overlapping OOS folds, signals formed using data through a close, simulated fills at the next open, and returns measured next-open to following-open.
- The frozen cost model includes commission, spread, slippage, volume-scaled market impact, prior-day dollar-volume participation limits and short borrow. The defaults are assumptions, not broker quotes.
- Factor construction uses the installed Alpha Zoo signal engine and upstream equal-volatility optimizer. Construction itself is not a backtest and does not include costs.
- The paper monitor persists accepted daily bars, rejects duplicate/stale dates, simulates next-open fills, and maintains isolated cash, positions, fees and equity state. It does not connect to a broker.
- The pinned Vibe-Trading 0.1.21 runtime smoke test passed: 478 Alpha Zoo factors loaded, registry health had zero failures, CLI and equal-volatility optimizer passed, and Yahoo returned 10 recent AAPL daily bars in USD.

## Findings and limitations

### Frozen strategy integrity and construction

- Hash integrity is implemented and verified by the read/promotion/monitor code paths.
- Factor selection is caller-specified. The workflow does not search or tune parameters, which reduces in-run tuning, but it does not correct for researcher's multiple-testing or selection bias across previously tried factors.
- The equal-volatility optimizer uses a prior-return lookback and per-name caps. The cap can leave residual cash; it does not guarantee fully invested exposure.
- Historical universe membership and currency consistency are boolean caller attestations. The platform does not independently verify point-in-time constituent membership or FX provenance.
- Fundamental/valuation factor inputs are not made point-in-time safe by OHLCV ingestion. Any such factors require independently sourced point-in-time inputs.
- The frozen price-basis field distinguishes raw from split-adjusted data, but dividends, taxes, FX conversion, corporate actions and borrow availability/locate fees are not modeled.
- The equal-weight benchmark is gross of costs, so strategy-vs-benchmark comparisons are not fully apples-to-apples after costs.

### Historical stress testing

- No dedicated bull/bear/sideways, volatility-regime, liquidity-shock or slippage-shock stress-test endpoint/runner exists yet.
- No bootstrap or permutation-based robustness test is implemented.
- No explicit multiple-testing correction or factor-selection-bias estimate is reported.
- Survivorship-bias protection is currently an attestation, not a verifiable point-in-time constituent data audit.

### Automated paper trading

- The monitor is event-driven by client-submitted daily bars. It does not independently poll a market-data provider or run on a persistent schedule.
- A live Yahoo smoke test proves provider connectivity only; 10 AAPL bars are not enough for a multi-symbol, 60+ bar factor-monitor history or a valid strategy evaluation.
- The monitor stores the latest state and fills, but there is no durable per-day equity-mark history for a proper realized paper-performance time series.

### Performance reporting

- The current monitor response returns equity marks for the submitted batch and cumulative state, while its GET endpoint returns current state and recent fills.
- A durable report covering net return, annualized Sharpe, max drawdown, win rate, turnover, benchmark-relative performance, target-vs-actual drift and data-quality alerts is not yet implemented.
- Fee components are combined into a fill fee in the paper ledger, so historical component-level reconciliation is not currently available from fills alone.

## Execution blockers

The inspected runtime has no local `data/trade_oracle.sqlite3` database and therefore no accessible user strategy manifest, promoted paper strategy or attached paper account to audit/run. The available public-provider smoke response has only 10 bars for one ticker. No live paper results or strategy-specific stress metrics can responsibly be calculated from that evidence.

## Decision

**NO-GO for any live deployment.** The current implementation is suitable for further controlled research and simulated testing only. A strategy-specific go/no-go decision requires an actual frozen manifest and its complete point-in-time dataset, a sufficiently long multi-symbol history, dedicated regime/liquidity stress testing, durable paper equity history and an independent review. Broker execution remains disabled.

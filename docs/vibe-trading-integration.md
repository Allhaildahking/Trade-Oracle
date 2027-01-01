# Vibe-Trading integration

Upstream project: https://github.com/HKUDS/Vibe-Trading

Trade Oracle retains its deterministic market-analysis, risk-validation and
demo-only MT5 code. The Vibe-Trading package is an optional research runtime;
it does not replace Oracle's execution controls.

## Install and enable

Install the pinned optional runtime:

```bash
python -m pip install -e ".[dev,vibe-trading]"
```

Set `VIBE_TRADING_ENABLED=true` and optionally set `VIBE_TRADING_HOME` to a
directory outside the Trade Oracle repository. Configure provider credentials
for the Vibe runtime separately. Oracle secrets are not inherited by its
subprocess environment.

## Connected capabilities

- Read-only Alpha Zoo registry listing and factor metadata/source details.
- Persistent Alpha Zoo benchmark jobs using the upstream `alpha bench`
  command, with allowlisted zoo/universe values, bounded inputs, one active
  worker and a 20-minute process timeout.
- Oracle's own authenticated quantitative backtester using chronological
  Oracle decisions with point-in-time PairBias and event-known-at inputs.
- Oracle's own frozen factor-strategy workflow: cost-aware walk-forward
  validation, hashed manifests/datasets, paper-readiness gates and a separate
  simulated paper-strategy ledger.
- Research projects/artifacts, restricted Groq research specialists, manual
  paper orders, portfolio exposure analysis and theoretical
  Black-Scholes-Merton options analytics.

The Oracle factor-strategy workflow is implemented in Oracle's APIs; it is
not the same thing as exposing Vibe-Trading's private project or portfolio
state.

## Shared-runtime privacy and process boundary

The hosted service uses one configured `VIBE_TRADING_HOME`. That is not a
per-user sandbox. The adapter therefore exposes only static Alpha Zoo
metadata and bounded benchmark jobs; it does not expose upstream user-owned
project records, portfolio snapshots or paper accounts.

The adapter validates command arguments, uses `shell=False`, bounds output
and execution time, and passes a sanitized process environment. It does not
expose Vibe's unrestricted agent orchestrator, generated-code execution,
broker execution, upstream API server or MCP server. Do not enable untrusted
generated-code execution in an environment containing secrets.

## Remaining work and limits

- Per-user Vibe runtime homes or isolated worker containers before exposing
  user-owned upstream project/portfolio data.
- Automated, independent market-data polling and robust stale-data handling
  for paper monitoring; the current monitor accepts client-submitted daily
  bars.
- Distributed worker leases before running multiple Trade Oracle service
  instances.
- Regime, liquidity and slippage stress testing, multiple-testing/selection
  bias controls, and sufficiently long point-in-time datasets for each
  candidate strategy.
- Verified PostgreSQL backups and restore drills, login rate limiting,
  verified-email recovery, password recovery, secret rotation and branch
  protection before production deployment.

PostgreSQL support and production fail-closed database configuration are
already in the application. They do not by themselves provide backups,
restore guarantees or production readiness.

All AI research output is advisory. Oracle's deterministic risk controls
remain authoritative. No live broker route is exposed by this integration,
and no live performance or profitability claim is made.

## Attribution

Vibe-Trading is distributed under the MIT License. Retain its copyright and
license notice when redistributing the upstream package or any copied
substantial portions. Review upstream LICENSE and NOTICE files before
vendoring source code.

# Vibe-Trading platform integration

Upstream project: https://github.com/HKUDS/Vibe-Trading

Trade Oracle keeps its existing deterministic SMC/multi-timeframe analysis,
risk validation, reporting and demo-only MT5 execution. The integration adds
selected Vibe-Trading capabilities behind authenticated Oracle services.

## Install and enable

Install the optional upstream runtime:

```bash
python -m pip install -e ".[dev,vibe-trading]"
```

Set `VIBE_TRADING_ENABLED=true` and optionally set `VIBE_TRADING_HOME` to an
existing Vibe-Trading home directory outside the Trade Oracle repository. The upstream runtime must be configured
with its own provider credentials. Oracle secrets are not inherited by its
subprocess environment.

## Connected now

- Read-only Alpha Zoo registry listing and metadata/source details.
- Persistent Alpha Zoo benchmark jobs using upstream `alpha bench`.
- Benchmark input allowlists for zoo and cross-sectional universe, a maximum
  ten-year period, top-N/horizon/random-seed limits, one active worker and a
  20-minute process timeout. Strict random-control validation is enabled by
  default.
- Oracle's own authenticated quantitative backtester, which reuses the
  chronological Oracle decision pipeline with point-in-time PairBias and
  event-known-at inputs.
- Oracle research projects/artifacts, restricted Groq research specialists,
  manual paper order ledger, portfolio exposure analysis and theoretical
  Black-Scholes-Merton options analytics.

## Shared-runtime privacy boundary

The current deployment uses one configured `VIBE_TRADING_HOME`. That is not
a per-user sandbox. Therefore the CLI adapter exposes only the static Alpha
Zoo registry and does not expose upstream project records, personal portfolio
snapshots, paper accounts, or other user-owned Vibe data. Trade Oracle's own
research projects, artifacts, journals, backtests, paper accounts and
analytics are stored with user ownership in its database.

The adapter uses argument allowlists, `shell=False`, bounded output and
timeouts, and a sanitized process environment. It does not expose Vibe's
unrestricted agent orchestrator, generated-code execution, broker execution,
upstream API server or MCP server.

## Remaining upstream work

- Full Vibe factor-portfolio strategy construction and research workflow
  integration.
- Per-user Vibe runtime homes or isolated worker containers before exposing
  user-owned upstream project/portfolio data.
- Resource and network isolation for long-running quantitative workers.
- Automated paper fills, live market-data feeds and mark-to-market reconciliation.
- Production PostgreSQL storage, migrations, backups, rate limits, account
  recovery, secrets management and deployment hardening.

Vibe-Trading's generated strategy code can execute locally and may access the
network. Do not enable untrusted code execution in an environment containing
secrets. All AI research output remains advisory. Trade Oracle's deterministic
risk checks remain authoritative; no live broker route is exposed.

## Attribution

Vibe-Trading is distributed under the MIT License. Retain its copyright and
license notice when redistributing the upstream package or any copied
substantial portions. Review upstream LICENSE and NOTICE files before
vendoring source code.

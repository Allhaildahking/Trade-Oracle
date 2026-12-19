# Vibe-Trading platform integration

Trade Oracle integrates HKUDS/Vibe-Trading as its quantitative research and
portfolio-analysis foundation while retaining the existing Oracle analysis,
risk-validation, reporting, and demo execution code.

Upstream project: https://github.com/HKUDS/Vibe-Trading

## Integration principles

- Keep Trade Oracle as the product and system of record.
- Preserve the deterministic SMC and multi-timeframe Oracle pipeline.
- Use Vibe-Trading for research workflows, strategy backtests, factor/alpha
  research, paper portfolios, portfolio analytics, options analysis, and
  research projects.
- Keep AI-generated strategy code and research outputs untrusted until
  validated and reviewed.
- Do not expose Vibe-Trading live broker execution, API server, or MCP server
  through the initial adapter.
- Route any future broker execution through Trade Oracle's own execution
  guard. The existing MT5 adapter remains demo-only.

## Install

The integration is optional so existing lightweight Trade Oracle installs
and the current test environment do not inherit Vibe-Trading's larger
dependency set.

    python -m pip install -e ".[dev,vibe-trading]"

Enable it only in an environment where the package has been installed:

    VIBE_TRADING_ENABLED=true
    VIBE_TRADING_HOME=/path/to/trade-oracle-research-home

VIBE_TRADING_HOME is optional. When set, it must point to an existing
directory used as the Vibe-Trading runtime home.

## Current adapter boundary

backend/app/integrations/vibe_trading.py provides:

- Runtime and package-version detection.
- A bounded subprocess adapter with no shell invocation.
- A sanitized child-process environment that does not inherit Oracle, broker,
  cloud, or model-provider secrets.
- A strict read-only CLI boundary for Alpha Zoo listing/details, research
  project listing/details/search/export, and portfolio snapshot/history/change
  reads.
- Explicit exclusion of paper-account mutations, strategy creation/benchmark
  execution, portfolio refresh/rebalance, broker execution, the upstream API
  server, and MCP server entrypoints.

This is a read-only integration foundation, not a claim that every upstream
screen or workflow is already exposed in the Trade Oracle UI. The remaining work is to
connect these capabilities to authenticated Trade Oracle application routes,
persistent storage, and frontend screens, then run the upstream and Oracle
test suites together.

## Capability mapping

| Vibe-Trading capability | Trade Oracle destination |
| --- | --- |
| Natural-language research | Research workspace |
| Backtesting engines | Quant research and strategy lab |
| Alpha Zoo | Factor and alpha explorer |
| Paper trading | Simulated accounts and forward tracking |
| Portfolio Studio | Portfolio and risk dashboard |
| Options analytics | Options lab |
| Research projects and artifacts | Persistent research library |
| Skills and desk playbooks | Specialist research workflows |

## Safety and validation

Vibe-Trading's own documentation warns that generated strategy code executes
locally in a subprocess and remains network-capable for market-data loaders.
Do not run untrusted strategies in an environment containing secrets or
services they should not access.

A backtest result is historical evidence, not a profitability guarantee.
Paper trading is simulation, not broker execution. Oracle's deterministic
risk checks remain authoritative and a no-trade decision remains valid.

## Attribution

Vibe-Trading is distributed under the MIT License. Retain its copyright and
license notice when redistributing the upstream package or any copied
substantial portions. Its repository also contains additional third-party
attribution notices for bundled factor definitions and fonts. Review the
upstream LICENSE and NOTICE before vendoring source files.

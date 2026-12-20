# Trade Oracle authenticated workspace API

## Run locally

Install the API runtime and development tools:

```bash
python -m pip install -e ".[dev]"
uvicorn app.main:app --app-dir backend --env-file .env --reload
```

To enable the upstream Vibe-Trading Alpha Zoo registry and benchmark worker,
also install `.[vibe-trading]`, configure its own provider credentials, set
`VIBE_TRADING_ENABLED=true`, and optionally set `VIBE_TRADING_HOME` to an
existing Vibe-Trading home directory outside the Trade Oracle repository.

The workspace is served at `http://127.0.0.1:8000/`; OpenAPI is at
`/api/docs`. SQLite defaults to `data/trade_oracle.sqlite3`. Set
`TRADE_ORACLE_DATABASE` to a persistent disk path in hosted environments.
SQLite is single-instance storage; migrate to PostgreSQL before horizontal
scaling.

## Authentication

Register with `POST /api/v1/auth/register` or log in with
`POST /api/v1/auth/login`. Both return an opaque bearer token. Send it as
`Authorization: Bearer <token>`. Sessions expire after 14 days and logout
revokes the current token. Passwords use salted PBKDF2-HMAC-SHA256 hashes.
The browser keeps the token in session storage.

Serve over HTTPS outside local development. Rate limiting, verified-email
recovery, admin controls and managed secrets remain production-hardening work.

## Authenticated endpoints

All workspace routes require authentication and scope records to the signed-in
user:

- `GET/POST /api/v1/research/projects`
- `GET/POST /api/v1/research/artifacts`
- `GET/POST /api/v1/journal`
- `GET /api/v1/agents`
- `POST /api/v1/agents/{role}/run`
- `GET/POST /api/v1/paper/accounts`
- `GET/POST /api/v1/paper/orders`
- `POST /api/v1/paper/orders/{id}/close`
- `GET/POST /api/v1/portfolio/snapshots`
- `POST /api/v1/portfolio/analyze`
- `GET/POST /api/v1/options/snapshots`
- `POST /api/v1/options/analyze`
- `GET/POST /api/v1/backtests`
- `GET /api/v1/modules`
- `GET /api/v1/research/runtime`
- `POST /api/v1/research/command`
- `GET/POST /api/v1/research/alpha-bench`
- `GET /api/v1/research/alpha-bench/{job_id}`

## Connected capability boundaries

**Backtesting:** `POST /api/v1/backtests` invokes the existing chronological
Oracle replay engine. It requires historical candles, timezone-aware
point-in-time PairBias snapshots and economic events with `known_at`
timestamps. Results are persisted per user. The service limits datasets to
50,000 candles and 10,000 five-minute bars.

**Specialists:** market researcher, strategy analyst and risk reviewer use the
existing Groq reasoning adapter. They can read only supplied context and save
a report. They have no shell, browser, file, broker, order or execution tools.

**Paper trading:** USD accounts only. Orders use manual simulated entry and
exit prices, a 1% per-position balance-risk cap, and realized P&L accounting.
There is no live quote feed, automatic stop/target monitor or broker routing.

**Portfolio:** calculates gross/net exposure and position weights from supplied
marked values. All positions must already be in the selected base currency;
there is no FX conversion or broker reconciliation.

**Options:** Black-Scholes-Merton theoretical European option price and Greeks.
Volatility is a decimal (0.25 = 25%). No live option chain, volatility surface,
dividend calendar or transaction-cost model is connected.

**Vibe-Trading:** the shared runtime adapter exposes only static Alpha Zoo
list/details. It does not expose Vibe's user-owned projects or portfolio
snapshots because `VIBE_TRADING_HOME` is currently shared by the service.
Alpha Zoo factor benchmarks run in a persistent single-worker subprocess with
approved zoo/universe values, a ten-year period cap, bounded top-N/horizon/
random-seed values and a 20-minute timeout. Strict random-control validation
is enabled by default. Full Vibe agent orchestration, factor-portfolio
construction and automated paper trading remain outside the current adapter.

## Storage and deployment

SQLite uses WAL mode and foreign-key enforcement. Its database file must live
on durable storage; container ephemeral storage is not durable. Do not run
multiple service replicas against one SQLite file. A PostgreSQL migration,
backup/restore procedure and production deployment configuration are still
required before production use.

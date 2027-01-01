# Trade Oracle authenticated workspace API

## Run locally

Install the API runtime and development tools:

```bash
python -m pip install -e ".[dev]"
uvicorn app.main:app --app-dir backend --env-file .env --reload
```

To enable the optional Vibe-Trading runtime, install `.[vibe-trading]`,
configure its own provider credentials, set `VIBE_TRADING_ENABLED=true`, and
optionally set `VIBE_TRADING_HOME` to a directory outside this repository.

The workspace is served at `http://127.0.0.1:8000/`; OpenAPI is at
`/api/docs`. Local development defaults to SQLite at
`data/trade_oracle.sqlite3`. `TRADE_ORACLE_DATABASE` changes that SQLite
path; it does not configure PostgreSQL.

## Storage and hosted deployment

- If `DATABASE_URL` is set, the application uses PostgreSQL.
- When `APP_ENV=production`, `DATABASE_URL` is mandatory. Startup refuses
  to fall back to SQLite, because hosted container filesystems may be
  ephemeral.
- SQLite remains intended for local development and single-instance use.
  Do not run multiple service replicas against one SQLite file.
- The Alpha Zoo benchmark worker and restart-recovery design currently assume
  one active Trade Oracle service instance. Keep the service at one instance
  until worker leases/distributed coordination are implemented.
- Configure database backups and test restoration before production use.
  A successful health check does not prove backup recoverability or user-data
  persistence across redeploys.

## Authentication

Register with `POST /api/v1/auth/register` or log in with
`POST /api/v1/auth/login`. Both return an opaque bearer token. Send it as
`Authorization: Bearer <token>`. Sessions expire after 14 days and logout
revokes the current token. Passwords use salted PBKDF2-HMAC-SHA256 hashes.
The browser keeps the token in session storage.

Serve over HTTPS outside local development. Login rate limiting, verified
email, password recovery, administrative account controls and managed secret
rotation remain production-hardening work. Do not treat the current
registration/login flow as production-ready account security.

## Authenticated endpoints

Workspace routes require authentication and scope stored records to the
signed-in user. Principal route groups include:

- `GET/POST /api/v1/research/projects`
- `GET/POST /api/v1/research/artifacts`
- `GET/POST /api/v1/journal`
- `GET /api/v1/agents` and `POST /api/v1/agents/{role}/run`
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
- `/api/v1/research/factor-strategies` for frozen strategy validation
- `/api/v1/paper/strategies` for simulated factor-strategy monitoring

## Connected capability boundaries

**Backtesting:** `POST /api/v1/backtests` invokes the chronological Oracle
replay engine. It requires historical candles, timezone-aware point-in-time
PairBias snapshots and economic events with `known_at` timestamps. Results
are persisted per user. Dataset sizes are bounded by the API.

**Specialists:** market researcher, strategy analyst and risk reviewer use the
Groq reasoning adapter. They can read supplied context and save reports. They
have no shell, browser, file, broker, order or execution tools.

**Manual paper trading:** USD accounts only. Orders use manually supplied
simulated entry and exit prices and enforce a 1% per-position balance-risk
cap. There is no live quote feed, automatic stop/target monitor or broker
routing.

**Factor-strategy paper monitoring:** strategies must first pass the frozen,
cost-aware walk-forward validation and explicit promotion gates. Monitoring
uses client-submitted daily bars, next-open simulated fills and a separate
paper ledger. It does not independently poll market data or submit broker
orders.

**Portfolio:** calculates gross/net exposure and position weights from
supplied marked values. Positions must already use the selected base currency;
there is no FX conversion or broker reconciliation.

**Options:** Black-Scholes-Merton theoretical European option price and Greeks.
Volatility is a decimal (0.25 = 25%). No live option chain, volatility surface,
dividend calendar or transaction-cost model is connected.

**Vibe-Trading:** the shared runtime adapter exposes only static Alpha Zoo
list/details and bounded benchmark jobs. It does not expose Vibe's
user-owned projects or portfolio snapshots because `VIBE_TRADING_HOME` is
shared by the service. Oracle's native frozen factor-strategy validation and
paper-monitoring APIs are separate components; they do not grant users access
to Vibe's shared private runtime state.

## Release boundary

Trade Oracle is suitable for controlled research and simulated testing only.
A green CI run or `/api/v1/health` response is not evidence of trading
profitability, broker execution reliability, hosted account persistence or
production readiness. Do not enable live broker execution.

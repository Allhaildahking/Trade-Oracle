# Trade Oracle authenticated workspace API

## Run locally

Install the API runtime, development tools and optional upstream research runtime:

```bash
python -m pip install -e ".[dev,vibe-trading]"
uvicorn app.main:app --app-dir backend --env-file .env --reload
```

The web workspace is served at `http://127.0.0.1:8000/`; the OpenAPI page is
at `/api/docs`. The SQLite database defaults to
`data/trade_oracle.sqlite3`. Set `TRADE_ORACLE_DATABASE` to a persistent disk
path before starting the service in a hosted environment. SQLite is suitable
for a single-instance deployment; use PostgreSQL before scaling to multiple
application instances.

## Authentication

Create an account with `POST /api/v1/auth/register` or sign in with
`POST /api/v1/auth/login`. Both return an opaque bearer token. Send it as
`Authorization: Bearer <token>`. Sessions expire after 14 days and logout
revokes the current token. Passwords are stored as salted PBKDF2-HMAC-SHA256
hashes; raw passwords and bearer tokens are never stored in the database.

The browser keeps the token in session storage, so it is removed when the
browser tab session ends. Serve the application only over HTTPS outside local
development. Add rate limiting, verified-email recovery, administrator
controls and a managed secrets store before public production launch.

## Persistent endpoints

All workspace endpoints require authentication and scope queries by the
authenticated user ID:

- `GET/POST /api/v1/research/projects`
- `GET/POST /api/v1/research/artifacts`
- `GET/POST /api/v1/journal`
- `GET /api/v1/agents` and `POST /api/v1/agents/{role}/run` (Groq-backed, permission-limited research specialists)
- `GET /api/v1/paper/orders`, `POST /api/v1/paper/orders`, and `POST /api/v1/paper/orders/{id}/close` (manual simulated fills; 1% risk cap)
- `GET/POST /api/v1/paper/accounts`
- `GET/POST /api/v1/portfolio/snapshots` and `POST /api/v1/portfolio/analyze`
- `GET/POST /api/v1/options/snapshots` and `POST /api/v1/options/analyze` (Black-Scholes-Merton estimates)
- `GET/POST /api/v1/backtests` (chronological Oracle replay with historical PairBias and event-known-at inputs)
- `GET /api/v1/modules`
- `GET/POST /api/v1/research/alpha-bench` and `GET /api/v1/research/alpha-bench/{job_id}` (single-worker, persistent Vibe Alpha Zoo benchmark jobs)
- `GET /api/v1/research/runtime`
- `POST /api/v1/research/command`

The research command endpoint accepts only the adapter's explicitly permitted
read-only Vibe-Trading commands. Agent orchestration, generated-code execution,
paper order simulation, live broker routes, upstream API hosting and MCP are
not exposed.

## Current integration boundary

The existing Oracle analysis and backtesting engines remain in the Python
package. The authenticated service currently persists research, journal,
paper-account records and portfolio/options snapshots. It does not yet submit
backtest jobs to the historical engine, simulate paper fills, compute portfolio
risk or options Greeks, or run specialist agents. Those are separate adapters
and workers still to be implemented and tested; the workspace labels these
modules as pending rather than pretending they're ready.

## Storage and deployment

SQLite uses WAL mode and foreign-key enforcement. Its file must live on durable
storage. A container's ephemeral filesystem is not durable. For hosted
production, provision a persistent disk and point `TRADE_ORACLE_DATABASE` at
that mount. Do not run multiple service replicas against one SQLite file.

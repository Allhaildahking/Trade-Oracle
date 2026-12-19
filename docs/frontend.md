# Trade Oracle frontend

The unified responsive frontend in `frontend/` is served by the authenticated
FastAPI application. It contains overview, research, Alpha Zoo, backtesting,
specialist agents, paper trading, portfolio, options and journal views.

## Run

```bash
python -m pip install -e ".[dev]"
uvicorn app.main:app --app-dir backend --env-file .env --reload
```

For upstream Alpha Zoo browsing and benchmark jobs, also install
`.[vibe-trading]`, set `VIBE_TRADING_ENABLED=true`, and configure the
Vibe-Trading runtime's own provider credentials. The Vibe runtime must not
share private user data across accounts.

## Connected functionality

- Account registration/login and authenticated API calls.
- User-owned research projects, research artifacts and journals.
- Oracle historical backtest submission and saved results.
- Restricted Groq research specialists that save advisory reports.
- Manual-fill USD paper accounts and orders with a 1% balance-risk cap.
- Portfolio gross/net exposure analysis.
- Black-Scholes-Merton option pricing and Greeks.
- Alpha Zoo metadata browsing and persistent strict benchmark jobs when the
  optional upstream runtime is enabled.

## Boundaries

Paper orders use manually supplied prices; there is no live quote feed or
automatic stop/target monitoring. Portfolio calculations assume one currency.
Options calculations are theoretical and do not fetch live chains. Specialist
agents have no tools or execution permissions. The upstream Vibe shared-home
adapter exposes static Alpha Zoo metadata only; it does not expose private
upstream project or portfolio records. No live broker order endpoint is
connected. See [Platform API](platform-api.md) for the detailed API and
deployment boundary.

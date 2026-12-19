# Trade Oracle frontend

The unified frontend in `frontend/` is served by the authenticated FastAPI
application. It contains workspace navigation for overview, research,
backtesting, specialist agents, paper trading, portfolio, options and journal.

## Run

Install the runtime and start the API from the repository root:

```bash
python -m pip install -e ".[dev]"
uvicorn app.main:app --app-dir backend --env-file .env --reload
```

Open `http://127.0.0.1:8000/`. Create an account using a password of at least
12 characters containing letters and numbers. The browser session uses a
bearer token held in session storage.

## Connected functionality

Research projects, research artifacts, journal entries, paper-account records,
portfolio snapshots and options snapshots are saved through authenticated
API endpoints. Records are scoped to the signed-in user.

## Not yet connected

Backtest job submission, paper order simulation, specialist-agent execution,
portfolio calculations and options pricing are not active yet. The interface
marks those capabilities as pending or locked. It does not connect to MT5 or
submit broker orders. See [Platform API](platform-api.md) for the current
service boundary and deployment requirements.

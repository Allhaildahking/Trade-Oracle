# Data providers

Trade Oracle keeps external services behind provider adapters so the analysis modules can work with normalized data structures.

## Used by the default live runner

| Provider | Purpose | Environment variable |
|---|---|---|
| Twelve Data | Price candles and quotes | `TWELVE_DATA_API_KEY` |
| Finance calendar adapter | Scheduled economic events | See adapter configuration |
| Alpha Vantage | Market news and sentiment | `ALPHA_VANTAGE_API_KEY` |

The default runner is assembled in `backend/app/data/providers.py`.

## Additional adapters

| Adapter | Purpose | Environment variable |
|---|---|---|
| FRED | Historical macroeconomic observations | `FRED_API_KEY` |
| Trading Economics | Economic-calendar data | `TRADING_ECONOMICS_API_KEY` |
| Groq | Optional text reasoning and summaries | `GROQ_API_KEY` |

These adapters are available in the codebase but are not all wired into the default live runner. In particular, the deterministic analysis and risk checks remain separate from the optional Groq reasoning client.

## Data flow

`Provider → normalized model → validation → analysis`

The analysis engine should consume normalized models rather than vendor-specific response formats. Provider failures and stale data should be handled explicitly; missing or unreliable inputs must not be presented as valid market evidence.

## Economic calendar feed

The repository also contains a scheduled GitHub Actions workflow that imports an open-source Forex Factory calendar scraper and refreshes `calendar/calendar.json`. The scraper is maintained outside this repository. Review its source, licence, data terms, and availability before relying on or redistributing the generated feed.

## Configuration and security

1. Copy `.env.example` to `.env`.
2. Add only the credentials for services you intend to use.
3. Store GitHub Actions credentials as repository secrets.
4. Never commit real API keys, bot tokens, or account identifiers.

Provider availability, rate limits, pricing, and terms can change independently of this project.

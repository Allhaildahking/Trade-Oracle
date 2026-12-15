# Demo auto-trading setup (Windows)

The trader is restricted to MT5 demo accounts. It refuses to start on a live account and re-checks the account type before each order. Demo execution has not yet been validated against a connected broker terminal.

## Prerequisites

- A Windows PC or Windows VPS.
- MetaTrader 5 desktop installed and logged in to your broker's **demo** account.
- Python 3.13 or newer.
- Internet access for the free GDELT news endpoint (no API key required).

In MT5, open **Tools > Options > Expert Advisors** and enable **Allow algorithmic trading**. Keep the terminal open while Trade Oracle runs.

## One-time setup

1. Open PowerShell and clone the repository:

   ```powershell
   git clone https://github.com/Allhaildahking/Trade-Oracle.git
   cd Trade-Oracle
   python -m venv .venv
   .venv\\Scripts\\Activate.ps1
   python -m pip install -e ".[dev,mt5]"
   ```

2. Create a `.env` file in the project folder:

   ```dotenv
   MT5_DEFAULT_SYMBOL=XAUUSD
   MT5_SYMBOL_MAP=EURUSD=YOUR_EURUSD_SYMBOL,GBPUSD=YOUR_GBPUSD_SYMBOL,USDJPY=YOUR_USDJPY_SYMBOL,USDCHF=YOUR_USDCHF_SYMBOL,XAUUSD=XAUUSDmicro,USDCAD=YOUR_USDCAD_SYMBOL
   MT5_SERVER_UTC_OFFSET_HOURS=0
   TELEGRAM_BOT_TOKEN=
   TELEGRAM_CHAT_ID=
   ```

   - Replace each placeholder with the exact name shown in your MT5 Market Watch. The gold mapping above uses the Deriv demo symbol verified for this setup: `XAUUSDmicro`.
   - `MT5_DEFAULT_SYMBOL` is Trade Oracle's internal symbol used by the read-only diagnostic; `MT5_SYMBOL_MAP` translates internal names to the broker's exact names.
   - The offset is the broker server clock minus UTC. Start at `0`; if the detected offset differs, the trader blocks entries and tells you the value to configure.
   - Never commit `.env`, enter your MT5 password into Trade Oracle, or share broker credentials.

3. Run the read-only terminal diagnostic:

   ```powershell
   python scripts/check_mt5_demo.py
   ```

   It should confirm the account is demo and print the selected symbol's quote and contract specifications. It does not submit orders.

## Stage 1: dry run

Run one scan without sending orders:

```powershell
python scripts/run_demo_trader.py --once
```

Review the account, symbol, quote, calendar status, signal age, and proposed order details. Then run the normal dry-run loop for several trading sessions:

```powershell
python scripts/run_demo_trader.py
```

It scans after each completed five-minute candle. Dry-run mode does not submit orders.

## Stage 2: demo orders

Only after the read-only diagnostic and dry-run output have been reviewed:

```powershell
python scripts/run_demo_trader.py --demo-orders --once
```

The `--once` flag limits this first execution test to one cycle. The continuous demo-order loop can be considered only after the first order, broker response, stop-loss, take-profit, position monitoring, and journal entry have all been verified.

## Current safety controls

- Demo accounts only; account type is checked at startup and before order submission.
- Per-trade cash risk is capped by the configured equity tier; low technical-score setups receive half the normal tier budget.
- One open position at a time and at most three order intents per day.
- Daily realized-loss stop is 6% for equity below USD 30 and 3% for equity of USD 30 or more.
- Stop-loss and take-profit are mandatory.
- Stale quotes, stale signals, excessive entry drift, wide spreads, expired risk checks, and unsupported symbols are rejected.
- High-impact calendar events block entries; the calendar cache is refused when stale or missing required coverage.
- New entries stop before the weekend; bot positions are flattened during the configured Friday/weekend window.
- Every order intent is journaled before submission to prevent accidental duplicate submissions after a restart.
- **Emergency stop:** create `trade-oracle-data/STOP`. The trader halts new entries. Remove the file only after reviewing why it was created.

## What is not proven

Automated tests validate code paths, not broker execution. The implementation has not yet been verified against your Deriv MT5 demo terminal. It has no independently established profitability. Keep this demo-only and record a meaningful sample of trades before considering any other use.

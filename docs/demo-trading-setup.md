# Demo auto-trading setup (Windows)

The trader **only works on MT5 demo accounts**. It refuses to start on a real account and re-checks before every order.
You have no PC, so rent a Windows VPS (about 2 GB RAM) and use it from your phone with a remote-desktop app.

## One-time setup
1. On the VPS install MetaTrader 5 and log in to your **demo** account. In MT5: Tools > Options > Expert Advisors > tick **Allow algorithmic trading**.
2. Install Python 3.13, then in a terminal:
   ```
   git clone https://github.com/Allhaildahking/Trade-Oracle.git
   cd Trade-Oracle
   git switch claude/demo-auto-trading
   python -m pip install -e ".[dev,mt5]"
   ```
3. Create a file named `.env` in the project folder:
   ```
   ALPHA_VANTAGE_API_KEY=your_key
   MT5_SYMBOL_MAP=EURUSD=EURUSDm,GBPUSD=GBPUSDm,USDJPY=USDJPYm,USDCHF=USDCHFm,XAUUSD=XAUUSDm
   MT5_SERVER_UTC_OFFSET_HOURS=2
   TELEGRAM_BOT_TOKEN=optional
   TELEGRAM_CHAT_ID=optional
   ```
   - Symbol names differ per broker: copy them exactly from MT5's Market Watch.
   - The offset is your broker's clock minus UTC. If it is wrong the trader tells you the right number and does not trade.
   - The free Alpha Vantage plan allows about 25 requests a day. The trader uses about 8.

## Step 1: dry run (no orders), 3 to 5 days
```
python scripts/run_demo_trader.py
```
It scans every 5 minutes and prints what it would do. Check that prices, news blocks and signals look sensible.

## Step 2: demo orders
```
python scripts/run_demo_trader.py --demo-orders
```

## Safety rules built in
- Demo accounts only. About 1% of equity risked per trade, always with a stop loss and a 1:2.5 target.
- One open position at a time, at most 3 trades a day, daily loss stop (3%, or 6% under 30 USD).
- No entry if a high-impact (red) event for either currency is within the next 4 hours or the last 30 minutes.
- Refuses stale prices, a calendar older than 3 hours, or one that does not cover today.
- No new trades from Friday 17:00 UTC; trades are closed from Friday 20:00 UTC.
- Every order is written to `trade-oracle-data/journal.jsonl` before it is sent, so a restart can never repeat it.
- **Emergency stop:** create an empty file `trade-oracle-data/STOP`. Delete it to resume. The trader also creates it itself after any unclear order result.

## What is not proven
Passing tests only proves the code follows its rules. It has **not** been run against a real MT5 terminal here, and there is no evidence yet that the strategy makes money. Judge it on 50 to 100 recorded demo trades before thinking about real money.

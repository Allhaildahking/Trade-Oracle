"""Run Trade Oracle against a logged-in MT5 DEMO terminal (Windows).

python scripts/run_demo_trader.py                  # dry run, never sends orders
python scripts/run_demo_trader.py --demo-orders    # places orders on the demo account

Settings (environment variables or a .env file in the project folder):
ALPHA_VANTAGE_API_KEY (required), MT5_TERMINAL_PATH, MT5_SYMBOL_MAP
(for example XAUUSD=XAUUSDm,EURUSD=EURUSDm), MT5_SERVER_UTC_OFFSET_HOURS,
TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
import sys
import time

from app.analysis.market_runner import MarketRunner
from app.analysis.runner import OracleRunner
from app.analysis.scanner import DEFAULT_ACTIVE_INSTRUMENTS
from app.data.alpha_vantage import AlphaVantageNewsProvider
from app.data.cache import CachedNewsProvider
from app.data.ff_export import LiveCalendarProvider
from app.delivery.telegram import TelegramSender
from app.execution.auto_trader import AutoTrader
from app.execution.journal import Journal
from app.execution.mt5_broker import MT5DemoBroker

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "trade-oracle-data"


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, separator, value = line.partition("=")
        if separator and not name.strip().startswith("#"):
            os.environ.setdefault(name.strip(), value.strip().strip("\"'"))


def lock_single_instance():
    """Two copies running together could place the same trade twice."""
    DATA.mkdir(exist_ok=True)
    handle = (DATA / "trader.lock").open("a+")
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise SystemExit("Another Trade Oracle trader is already running.") from None
    return handle


def build_notifier():
    chat = os.getenv("TELEGRAM_CHAT_ID")
    if not chat or not os.getenv("TELEGRAM_BOT_TOKEN"):
        return lambda message: None
    sender = TelegramSender.from_environment()
    return lambda message: sender.send_message(chat, message)


def seconds_to_next_scan(now: datetime) -> float:
    """Scan 20 seconds after each 5-minute candle closes."""
    return 300 - (now.timestamp() % 300) + 20


def main() -> int:
    parser = argparse.ArgumentParser(description="Trade Oracle demo trader")
    parser.add_argument("--demo-orders", action="store_true", help="send orders to the demo")
    parser.add_argument("--once", action="store_true", help="run one scan and exit")
    args = parser.parse_args()

    load_env_file(ROOT / ".env")
    lock = lock_single_instance()
    symbols = {
        key.strip(): value.strip()
        for key, _, value in (
            pair.partition("=")
            for pair in os.getenv("MT5_SYMBOL_MAP", "").split(",")
            if "=" in pair
        )
    }
    broker = MT5DemoBroker(
        symbols=symbols,
        server_utc_offset=timedelta(hours=float(os.getenv("MT5_SERVER_UTC_OFFSET_HOURS") or 0)),
    )
    broker.connect(os.getenv("MT5_TERMINAL_PATH") or None)
    try:
        account = broker.get_account_snapshot()
        if not account.is_demo:
            print("STOP: this is not a demo account.", file=sys.stderr)
            return 2
        notify = build_notifier()
        oracle = OracleRunner(
            market=broker,
            calendar=LiveCalendarProvider(DATA / "calendar.json", notify=notify),
            news=CachedNewsProvider(AlphaVantageNewsProvider(), ttl=timedelta(hours=3)),
        )
        trader = AutoTrader(
            broker=broker,
            scanner=MarketRunner(oracle=oracle),
            journal=Journal(DATA / "journal.jsonl"),
            stop_file=DATA / "STOP",
            send_orders=args.demo_orders,
            notify=notify,
        )
        mode = "DEMO ORDERS ON" if args.demo_orders else "DRY RUN (no orders)"
        print(f"Trade Oracle: {mode}, equity {account.equity} {account.currency}")
        print(f"Watching: {', '.join(DEFAULT_ACTIVE_INSTRUMENTS)}")
        print(f"To stop new orders, create the file {DATA / 'STOP'}")
        failures = 0
        while True:
            try:
                for line in trader.run_cycle():
                    print(f"{datetime.now(UTC):%H:%M} {line}")
                failures = 0
            except Exception as exc:  # keep running; the next cycle checks everything again
                failures += 1
                print(f"{datetime.now(UTC):%H:%M} cycle failed: {exc}", file=sys.stderr)
                try:
                    trader.journal.append("ERROR", error=str(exc))
                except Exception:
                    pass
                if args.once:
                    return 1
                if failures == 3:
                    trader._tell(f"Trade Oracle is failing repeatedly: {exc}")
                if failures % 3 == 0:  # the MT5 link may have dropped
                    try:
                        broker.close()
                        broker.connect(os.getenv("MT5_TERMINAL_PATH") or None)
                    except Exception as reconnect_error:
                        print(f"reconnect failed: {reconnect_error}", file=sys.stderr)
            if args.once:
                return 0
            time.sleep(seconds_to_next_scan(datetime.now(UTC)))
    except KeyboardInterrupt:
        print("Stopped. Open trades keep their stop loss and target at the broker.")
        return 0
    finally:
        broker.close()
        lock.close()


if __name__ == "__main__":
    raise SystemExit(main())

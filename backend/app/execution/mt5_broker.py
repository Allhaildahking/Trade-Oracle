"""MT5 adapter that can place orders on DEMO accounts only.

There is deliberately no setting that allows a real-money account.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from app.data.http import ProviderError
from app.execution.mt5_market_data import MetaTrader5MarketDataProvider

MAGIC = 26120901
_DONE = 10009  # TRADE_RETCODE_DONE; partial and placed are not full fills
_DEAL_ENTRY_IN = 0
_CLOSING_ENTRIES = {1, 2, 3}  # out, reverse, closed by opposite


@dataclass(frozen=True, slots=True)
class OrderResult:
    status: str  # FILLED, PARTIAL, REJECTED or UNKNOWN
    detail: str
    ticket: int | None = None
    filled_volume: Decimal | None = None
    fill_price: Decimal | None = None


@dataclass(frozen=True, slots=True)
class ClosedDeal:
    ticket: int
    position_id: int
    symbol: str
    profit: Decimal


class MT5DemoBroker:
    """Market data (with internal instrument names) plus demo order placement."""

    name = "mt5_demo"

    def __init__(
        self,
        mt5_module: Any | None = None,
        *,
        symbols: dict[str, str] | None = None,
        server_utc_offset: timedelta = timedelta(0),
    ) -> None:
        self.data = MetaTrader5MarketDataProvider(mt5_module)
        self.symbols = symbols or {}
        self.offset = server_utc_offset

    @property
    def mt5(self) -> Any:
        return self.data._mt5

    def connect(self, terminal_path: str | None = None) -> None:
        self.data.connect(terminal_path)

    def close(self) -> None:
        self.data.close()

    def symbol(self, instrument: str) -> str:
        return self.symbols.get(instrument, instrument)

    # Market data -----------------------------------------------------------

    def get_candles(self, instrument, timeframe, *, start=None, end=None, limit=500):
        try:
            candles = self.data.get_candles(
                self.symbol(instrument), timeframe, start=start, end=end, limit=limit
            )
        except (RuntimeError, ValueError) as exc:
            raise ProviderError(str(exc)) from exc
        # Position-based requests start at bar 1, so every bar is closed.
        return [
            replace(c, instrument=instrument, timestamp=c.timestamp - self.offset, is_complete=True)
            for c in candles
        ]

    def get_quote(self, instrument):
        try:
            quote = self.data.get_quote(self.symbol(instrument))
        except (RuntimeError, ValueError) as exc:
            raise ProviderError(str(exc)) from exc
        return replace(quote, instrument=instrument, timestamp=quote.timestamp - self.offset)

    def get_symbol_spec(self, instrument):
        return replace(
            self.data.get_symbol_spec(self.symbol(instrument)), instrument=instrument
        )

    def get_account_snapshot(self):
        return self.data.get_account_snapshot()

    # Account state ----------------------------------------------------------

    def open_exposure(self) -> int:
        """All open positions and pending orders, including manual ones."""
        positions = self.mt5.positions_get()
        orders = self.mt5.orders_get()
        if positions is None or orders is None:
            raise RuntimeError(f"MT5 positions unavailable: {self.mt5.last_error()}")
        return len(positions) + len(orders)

    def _deals(self, start: datetime, end: datetime) -> list[Any]:
        # Widen the query so a broker clock offset cannot hide deals.
        deals = self.mt5.history_deals_get(start - timedelta(days=1), end + timedelta(days=1))
        if deals is None:
            raise RuntimeError(f"MT5 history unavailable: {self.mt5.last_error()}")
        return list(deals)

    def _deal_time(self, deal: Any) -> datetime:
        return datetime.fromtimestamp(deal.time, UTC) - self.offset

    def realized_loss_today(self, now: datetime) -> Decimal:
        day = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        total = Decimal("0")
        for deal in self._deals(day, now):
            if deal.type not in (0, 1) or self._deal_time(deal) < day:
                continue  # deposits and other balance operations are not trading results
            total += _net(deal)
        return max(Decimal("0"), -total)

    def closed_deals(self, now: datetime) -> list[ClosedDeal]:
        """Closing deals from the last 14 days for positions this bot opened."""
        deals = self._deals(now - timedelta(days=14), now)
        ours = {
            d.position_id for d in deals if d.magic == MAGIC and d.entry == _DEAL_ENTRY_IN
        }
        return [
            ClosedDeal(d.ticket, d.position_id, d.symbol, _net(d))
            for d in deals
            if d.position_id in ours and d.entry in _CLOSING_ENTRIES
        ]

    # Orders -----------------------------------------------------------------

    def _filling(self, symbol: str) -> int:
        flags = getattr(self.mt5.symbol_info(symbol), "filling_mode", 0)
        if flags & 1:
            return self.mt5.ORDER_FILLING_FOK
        if flags & 2:
            return self.mt5.ORDER_FILLING_IOC
        return self.mt5.ORDER_FILLING_RETURN

    def place_market_order(
        self,
        *,
        instrument: str,
        direction: str,
        volume: Decimal,
        price: Decimal,
        stop_loss: Decimal,
        take_profit: Decimal,
    ) -> OrderResult:
        if direction not in ("BUY", "SELL"):
            raise ValueError("direction must be BUY or SELL")
        try:
            request = self._prepare(instrument, direction, volume, price, stop_loss, take_profit)
        except Exception as exc:  # nothing has been sent yet, so this is a clean rejection
            return OrderResult("REJECTED", f"not sent: {exc}")
        if isinstance(request, OrderResult):
            return request
        # An exception from order_send itself propagates: the outcome is unknown.
        result = self.mt5.order_send(request)
        if result is None:
            return OrderResult("UNKNOWN", f"no reply from broker: {self.mt5.last_error()}")
        if result.retcode == 10010:  # TRADE_RETCODE_DONE_PARTIAL
            return OrderResult(
                "PARTIAL",
                f"partial execution: {result.comment}",
                getattr(result, "order", None),
                Decimal(str(getattr(result, "volume", 0))) or None,
                Decimal(str(getattr(result, "price", 0))) or None,
            )
        if result.retcode != _DONE:
            # A placed order or timeout may still be active; reconcile before retrying.
            status = "UNKNOWN" if result.retcode in (10008, 10012) else "REJECTED"
            return OrderResult(status, f"retcode {result.retcode}: {result.comment}")
        return OrderResult(
            "FILLED",
            f"retcode {result.retcode}",
            result.order,
            Decimal(str(getattr(result, "volume", volume))),
            Decimal(str(getattr(result, "price", price))),
        )

    def _prepare(self, instrument, direction, volume, price, stop_loss, take_profit):
        if not self.get_account_snapshot().is_demo:
            return OrderResult("REJECTED", "not a demo account")
        terminal = self.mt5.terminal_info()
        if terminal is None or not terminal.trade_allowed:
            return OrderResult("REJECTED", "Algo Trading is switched off in the MT5 terminal")
        symbol = self.symbol(instrument)
        request = {
            "action": self.mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": float(volume),
            "type": self.mt5.ORDER_TYPE_BUY if direction == "BUY" else self.mt5.ORDER_TYPE_SELL,
            "price": float(price),
            "sl": float(stop_loss),
            "tp": float(take_profit),
            "deviation": 20,
            "magic": MAGIC,
            "comment": "TradeOracle demo",
            "type_time": self.mt5.ORDER_TIME_GTC,
            "type_filling": self._filling(symbol),
        }
        check = self.mt5.order_check(request)
        if check is None or check.retcode != 0:
            reason = getattr(check, "comment", None) or self.mt5.last_error()
            return OrderResult("REJECTED", f"broker pre-check failed: {reason}")
        return request

    def bot_positions(self) -> list[Any]:
        positions = self.mt5.positions_get()
        if positions is None:
            raise RuntimeError(f"MT5 positions unavailable: {self.mt5.last_error()}")
        return [p for p in positions if p.magic == MAGIC]

    def measured_offset(self, instrument: str) -> timedelta | None:
        """Broker clock minus UTC from a live tick, or None if it cannot be trusted."""
        tick = self.mt5.symbol_info_tick(self.symbol(instrument))
        if tick is None:
            return None
        raw = datetime.fromtimestamp(tick.time, UTC) - datetime.now(UTC)
        rounded = round(raw.total_seconds() / 1800) * 1800
        if abs(raw.total_seconds() - rounded) > 120:
            return None  # tick too old to tell
        return timedelta(seconds=rounded)

    def unprotected_positions(self) -> list[Any]:
        """Bot positions missing a stop loss or take profit."""
        positions = self.mt5.positions_get()
        if positions is None:
            raise RuntimeError(f"MT5 positions unavailable: {self.mt5.last_error()}")
        return [p for p in positions if p.magic == MAGIC and (not p.sl or not p.tp)]

    def close_position(self, position: Any) -> bool:
        if not self.get_account_snapshot().is_demo:
            return False
        tick = self.mt5.symbol_info_tick(position.symbol)
        if tick is None:
            return False
        is_buy = position.type == self.mt5.ORDER_TYPE_BUY
        result = self.mt5.order_send(
            {
                "action": self.mt5.TRADE_ACTION_DEAL,
                "symbol": position.symbol,
                "volume": position.volume,
                "type": self.mt5.ORDER_TYPE_SELL if is_buy else self.mt5.ORDER_TYPE_BUY,
                "position": position.ticket,
                "price": tick.bid if is_buy else tick.ask,
                "deviation": 50,
                "magic": MAGIC,
                "comment": "TradeOracle safety close",
                "type_time": self.mt5.ORDER_TIME_GTC,
                "type_filling": self._filling(position.symbol),
            }
        )
        return result is not None and result.retcode == _DONE


def _net(deal: Any) -> Decimal:
    return sum(
        (Decimal(str(getattr(deal, name, 0))) for name in ("profit", "commission", "swap", "fee")),
        Decimal("0"),
    )

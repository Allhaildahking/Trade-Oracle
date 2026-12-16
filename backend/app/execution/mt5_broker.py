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
    position_ticket: int | None = None
    protection_verified: bool = False


@dataclass(frozen=True, slots=True)
class ClosedDeal:
    ticket: int
    position_id: int
    symbol: str
    profit: Decimal


@dataclass(frozen=True, slots=True)
class BrokerDeal:
    ticket: int
    time_msc: int
    order_ticket: int
    position_id: int
    symbol: str
    entry: int
    deal_type: int
    volume: Decimal
    profit: Decimal
    commission: Decimal
    swap: Decimal
    fee: Decimal
    net: Decimal


@dataclass(frozen=True, slots=True)
class PositionLifecycle:
    position_id: int
    symbol: str
    entry_deals: tuple[int, ...]
    exit_deals: tuple[int, ...]
    opened_volume: Decimal
    closed_volume: Decimal
    net_realized: Decimal
    open_ticket: int | None
    open_volume: Decimal
    issues: tuple[str, ...] = ()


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

    def bot_deals(self, now: datetime) -> list[BrokerDeal]:
        """Return every deal belonging to Trade Oracle position identifiers."""
        deals = self._deals(datetime(2000, 1, 1, tzinfo=UTC), now)
        own_ids = {
            int(deal.position_id)
            for deal in deals
            if getattr(deal, "magic", None) == MAGIC
            and getattr(deal, "entry", None) == _DEAL_ENTRY_IN
            and int(getattr(deal, "position_id", 0) or 0) > 0
        }
        result = []
        for deal in deals:
            position_id = int(getattr(deal, "position_id", 0) or 0)
            if position_id not in own_ids:
                continue
            profit = Decimal(str(getattr(deal, "profit", 0) or 0))
            commission = Decimal(str(getattr(deal, "commission", 0) or 0))
            swap = Decimal(str(getattr(deal, "swap", 0) or 0))
            fee = Decimal(str(getattr(deal, "fee", 0) or 0))
            result.append(
                BrokerDeal(
                    ticket=int(deal.ticket),
                    time_msc=int(
                        getattr(deal, "time_msc", 0)
                        or int(getattr(deal, "time", 0) or 0) * 1000
                    ),
                    order_ticket=int(getattr(deal, "order", 0) or 0),
                    position_id=position_id,
                    symbol=str(deal.symbol),
                    entry=int(deal.entry),
                    deal_type=int(getattr(deal, "type", -1)),
                    volume=Decimal(str(deal.volume)),
                    profit=profit,
                    commission=commission,
                    swap=swap,
                    fee=fee,
                    net=profit + commission + swap + fee,
                )
            )
        return sorted(result, key=lambda item: item.ticket)

    def closed_deals(self, now: datetime) -> list[ClosedDeal]:
        """Closing deals for bot positions across the full available broker history."""
        return [
            ClosedDeal(deal.ticket, deal.position_id, deal.symbol, deal.net)
            for deal in self.bot_deals(now)
            if deal.entry in _CLOSING_ENTRIES
        ]

    def position_lifecycles(self, now: datetime) -> list[PositionLifecycle]:
        """Rebuild position volume from ordered entry, exit, and reversal deals."""
        deals = self.bot_deals(now)
        positions = self.bot_positions()
        open_by_id = {
            int(position.identifier): position
            for position in positions
            if getattr(position, "identifier", None)
        }
        grouped: dict[int, list[BrokerDeal]] = {}
        for deal in deals:
            grouped.setdefault(deal.position_id, []).append(deal)

        lifecycles = []
        for position_id, items in grouped.items():
            signed_volume = Decimal("0")
            opened = Decimal("0")
            closed = Decimal("0")
            entries: list[int] = []
            exits: list[int] = []
            issues: list[str] = []
            for deal in sorted(items, key=lambda item: (item.time_msc, item.ticket)):
                volume = deal.volume
                if volume <= 0 or deal.deal_type not in (0, 1):
                    issues.append(f"deal {deal.ticket} has invalid volume or direction")
                    continue
                delta = volume if deal.deal_type == 0 else -volume
                if deal.entry == _DEAL_ENTRY_IN:
                    opened += volume
                    signed_volume += delta
                    entries.append(deal.ticket)
                elif deal.entry == 2:
                    if signed_volume == 0 or signed_volume * delta >= 0:
                        issues.append(
                            f"reversal deal {deal.ticket} does not oppose an existing position"
                        )
                    if volume <= abs(signed_volume):
                        issues.append(
                            f"reversal deal {deal.ticket} does not exceed the existing position"
                        )
                    close_volume = min(abs(signed_volume), volume)
                    closed += close_volume
                    opened += max(Decimal("0"), volume - close_volume)
                    signed_volume += delta
                    exits.append(deal.ticket)
                    if volume > close_volume:
                        entries.append(deal.ticket)
                elif deal.entry in (1, 3):
                    if signed_volume == 0 or signed_volume * delta >= 0:
                        issues.append(
                            f"closing deal {deal.ticket} does not oppose an open position"
                        )
                    if volume > abs(signed_volume):
                        issues.append(
                            f"closing deal {deal.ticket} exceeds remaining position volume"
                        )
                    closed += volume
                    signed_volume += delta
                    exits.append(deal.ticket)
                else:
                    issues.append(f"deal {deal.ticket} has unsupported entry type {deal.entry}")

            position = open_by_id.get(position_id)
            open_volume = (
                Decimal(str(position.volume)) if position is not None else Decimal("0")
            )
            symbol = position.symbol if position is not None else items[0].symbol
            if abs(abs(signed_volume) - open_volume) > Decimal("0.00000001"):
                issues.append(
                    f"deal-derived open volume {abs(signed_volume)} differs from "
                    f"live broker volume {open_volume}"
                )
            lifecycles.append(
                PositionLifecycle(
                    position_id=position_id,
                    symbol=symbol,
                    entry_deals=tuple(entries),
                    exit_deals=tuple(exits),
                    opened_volume=opened,
                    closed_volume=closed,
                    net_realized=sum((deal.net for deal in items), Decimal("0")),
                    open_ticket=int(position.ticket) if position is not None else None,
                    open_volume=open_volume,
                    issues=tuple(issues),
                )
            )
        return sorted(lifecycles, key=lambda item: item.position_id)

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
        position, protection_error = self._verify_position_protection(
            instrument=instrument,
            direction=direction,
            deal_ticket=getattr(result, "deal", None),
            stop_loss=stop_loss,
            take_profit=take_profit,
        )
        if position is None:
            return OrderResult(
                "UNKNOWN",
                "broker fill protection could not be verified: " f"{protection_error}",
                getattr(result, "order", None),
                Decimal(str(getattr(result, "volume", volume))),
                Decimal(str(getattr(result, "price", price))),
            )
        return OrderResult(
            "FILLED",
            f"retcode {result.retcode}; broker-side SL/TP verified",
            getattr(result, "order", None),
            Decimal(str(getattr(result, "volume", volume))),
            Decimal(str(getattr(result, "price", price))),
            int(position.ticket),
            True,
        )

    def _prepare(self, instrument, direction, volume, price, stop_loss, take_profit):
        if not self.get_account_snapshot().is_demo:
            return OrderResult("REJECTED", "not a demo account")
        terminal = self.mt5.terminal_info()
        if terminal is None or not terminal.trade_allowed:
            return OrderResult("REJECTED", "Algo Trading is switched off in the MT5 terminal")
        symbol = self.symbol(instrument)
        info = self.mt5.symbol_info(symbol)
        if info is None:
            return OrderResult("REJECTED", f"broker symbol metadata unavailable for {symbol}")
        tick_size = Decimal(str(getattr(info, "trade_tick_size", 0) or 0))
        point = Decimal(str(getattr(info, "point", 0) or 0))
        if tick_size <= 0 or point <= 0:
            return OrderResult("REJECTED", "broker tick-size or point metadata is invalid")

        # Recheck the final volume against the *mapped broker symbol* immediately
        # before order_check/order_send. This is a second line of defence if the
        # symbol map or broker contract metadata differs from the sizing snapshot.
        try:
            requested_volume = Decimal(str(volume))
            minimum_volume = Decimal(str(info.volume_min))
            maximum_volume = Decimal(str(info.volume_max))
            volume_step = Decimal(str(info.volume_step))
        except (AttributeError, TypeError, ValueError):
            return OrderResult("REJECTED", "broker volume metadata is unavailable")
        if (
            requested_volume <= 0
            or minimum_volume <= 0
            or maximum_volume < minimum_volume
            or volume_step <= 0
        ):
            return OrderResult("REJECTED", "broker volume metadata or requested volume is invalid")
        if requested_volume < minimum_volume or requested_volume > maximum_volume:
            return OrderResult(
                "REJECTED",
                f"requested volume {requested_volume} is outside broker limits "
                f"{minimum_volume}..{maximum_volume} for {symbol}",
            )
        volume_steps = requested_volume / volume_step
        if volume_steps != volume_steps.to_integral_value():
            return OrderResult(
                "REJECTED",
                f"requested volume {requested_volume} is not aligned to broker step "
                f"{volume_step} for {symbol}",
            )

        entry, sl, tp = map(Decimal, (str(price), str(stop_loss), str(take_profit)))
        if any(
            (value / tick_size) != (value / tick_size).to_integral_value()
            for value in (entry, sl, tp)
        ):
            return OrderResult(
                "REJECTED", "entry, stop loss and take profit must align to broker tick size"
            )
        if direction == "BUY" and not (sl < entry < tp):
            return OrderResult("REJECTED", "BUY requires stop loss < entry < take profit")
        if direction == "SELL" and not (tp < entry < sl):
            return OrderResult("REJECTED", "SELL requires take profit < entry < stop loss")
        stops_level = Decimal(str(getattr(info, "trade_stops_level", 0) or 0))
        minimum_distance = stops_level * point
        if min(abs(entry - sl), abs(entry - tp)) < minimum_distance:
            return OrderResult("REJECTED", "SL/TP violates broker minimum stop distance")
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

    def _verify_position_protection(
        self,
        *,
        instrument: str,
        direction: str,
        deal_ticket: int | None,
        stop_loss: Decimal,
        take_profit: Decimal,
    ) -> tuple[Any | None, str]:
        """Resolve the filled deal to its MT5 position identifier, then verify SL/TP."""
        if not deal_ticket:
            return None, "broker did not return an execution deal ticket"
        symbol = self.symbol(instrument)
        history_getter = getattr(self.mt5, "history_deals_get", None)
        if history_getter is None:
            return None, "broker deal-history lookup is unavailable"
        try:
            deals = history_getter(ticket=deal_ticket)
        except Exception as exc:
            return None, f"execution deal lookup failed: {exc}"
        if deals is None:
            return None, f"execution deal lookup failed: {self.mt5.last_error()}"
        matching_deals = [
            deal for deal in deals
            if getattr(deal, "ticket", None) == deal_ticket
            and getattr(deal, "magic", None) == MAGIC
            and getattr(deal, "symbol", None) == symbol
            and getattr(deal, "entry", None) == _DEAL_ENTRY_IN
            and int(getattr(deal, "position_id", 0) or 0) > 0
        ]
        if len(matching_deals) != 1:
            return None, (
                "execution deal did not resolve to exactly one Trade Oracle entry "
                f"position (matches={len(matching_deals)})"
            )
        position_id = int(matching_deals[0].position_id)
        positions = self.mt5.positions_get(symbol=symbol)
        if positions is None:
            return None, f"positions_get failed: {self.mt5.last_error()}"
        candidates = [
            position for position in positions
            if getattr(position, "magic", None) == MAGIC
            and getattr(position, "identifier", None) == position_id
        ]
        if len(candidates) != 1:
            return None, (
                f"expected one live position for execution deal {deal_ticket} "
                f"(position_id={position_id}), found {len(candidates)}"
            )
        position = candidates[0]
        info = self.mt5.symbol_info(symbol)
        tick_size = Decimal(str(getattr(info, "trade_tick_size", 0) or 0))
        if tick_size <= 0:
            return None, "broker tick size unavailable during protection verification"
        actual_sl = Decimal(str(getattr(position, "sl", 0) or 0))
        actual_tp = Decimal(str(getattr(position, "tp", 0) or 0))
        tolerance = tick_size / Decimal("2")
        if actual_sl <= 0 or actual_tp <= 0:
            return None, f"broker position is unprotected (SL={actual_sl}, TP={actual_tp})"
        if abs(actual_sl - stop_loss) > tolerance or abs(actual_tp - take_profit) > tolerance:
            return None, (
                f"broker protection mismatch: expected SL/TP {stop_loss}/{take_profit}, "
                f"received {actual_sl}/{actual_tp}"
            )
        is_buy = getattr(position, "type", None) == self.mt5.ORDER_TYPE_BUY
        if (direction == "BUY") != is_buy:
            return None, "broker position direction differs from submitted order"
        open_price = Decimal(str(getattr(position, "price_open", 0) or 0))
        if open_price <= 0:
            return None, "broker position open price is unavailable"
        if direction == "BUY" and not (actual_sl < open_price < actual_tp):
            return None, "broker-side BUY protection is on the wrong side of entry"
        if direction == "SELL" and not (actual_tp < open_price < actual_sl):
            return None, "broker-side SELL protection is on the wrong side of entry"
        return position, "verified"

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
        """Close only a currently open, positively identified Trade Oracle position."""
        if not self.get_account_snapshot().is_demo:
            return False
        ticket = int(getattr(position, "ticket", 0) or 0)
        if ticket <= 0 or getattr(position, "magic", None) != MAGIC:
            return False
        live_positions = self.mt5.positions_get(ticket=ticket)
        if live_positions is None:
            return False
        matches = [
            item for item in live_positions
            if int(getattr(item, "ticket", 0) or 0) == ticket
            and getattr(item, "magic", None) == MAGIC
            and getattr(item, "symbol", None) == getattr(position, "symbol", None)
        ]
        if len(matches) != 1:
            return False
        live = matches[0]
        tick = self.mt5.symbol_info_tick(live.symbol)
        if tick is None:
            return False
        is_buy = live.type == self.mt5.ORDER_TYPE_BUY
        result = self.mt5.order_send(
            {
                "action": self.mt5.TRADE_ACTION_DEAL,
                "symbol": live.symbol,
                "volume": live.volume,
                "type": self.mt5.ORDER_TYPE_SELL if is_buy else self.mt5.ORDER_TYPE_BUY,
                "position": live.ticket,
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

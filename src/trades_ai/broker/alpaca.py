"""Alpaca broker wrapper: the only place that places orders.

Paper is the default. Live requires both `mode: live` and the environment
variable ALPACA_LIVE_CONFIRM=I_UNDERSTAND, which the user sets by hand.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from trades_ai.config import Settings

try:  # alpaca-py is a hard dependency, but keep import errors readable
    from alpaca.trading.enums import OrderSide, TimeInForce
    from alpaca.trading.requests import MarketOrderRequest, StopLossRequest
except ImportError as exc:  # pragma: no cover - installation problem
    raise ImportError("alpaca-py is required: pip install alpaca-py") from exc

LIVE_CONFIRM_TOKEN = "I_UNDERSTAND"


@dataclass
class Position:
    symbol: str
    qty: float
    avg_entry_price: float
    market_value: float


class Broker:
    def __init__(self, settings: Settings, client=None) -> None:
        self.settings = settings
        if settings.mode == "live" and os.environ.get("ALPACA_LIVE_CONFIRM") != LIVE_CONFIRM_TOKEN:
            raise RuntimeError(
                "refusing to trade live: set ALPACA_LIVE_CONFIRM=I_UNDERSTAND to confirm"
            )
        if client is None:
            from alpaca.trading.client import TradingClient

            client = TradingClient(
                settings.api_key,
                settings.secret_key,
                paper=(settings.mode == "paper"),
            )
        self.client = client

    @property
    def is_crypto_broker(self) -> bool:
        return True

    def account_equity(self) -> float:
        return float(self.client.get_account().equity)

    def day_pnl(self) -> float:
        account = self.client.get_account()
        last = getattr(account, "last_equity", None)
        if last in (None, ""):
            return 0.0
        return float(account.equity) - float(last)

    def positions(self) -> list[Position]:
        out = []
        for p in self.client.get_all_positions():
            out.append(
                Position(
                    symbol=p.symbol,
                    qty=float(p.qty),
                    avg_entry_price=float(p.avg_entry_price),
                    market_value=float(p.market_value),
                )
            )
        return out

    def is_market_open(self) -> bool:
        return bool(self.client.get_clock().is_open)

    def submit_entry(self, symbol: str, qty: float, stop_price: float, client_order_id: str) -> str:
        if qty is None or float(qty) <= 0:
            raise ValueError(f"refusing to submit a non-positive quantity for {symbol}: {qty}")

        is_crypto = "/" in symbol
        if is_crypto:
            # Alpaca crypto orders have no bracket or stop legs: the runner
            # enforces the stop client-side every cycle.
            order_data = MarketOrderRequest(
                symbol=symbol,
                qty=float(qty),
                side=OrderSide.BUY,
                time_in_force=TimeInForce.GTC,
                order_class="simple",
                client_order_id=client_order_id,
            )
        else:
            order_data = MarketOrderRequest(
                symbol=symbol,
                qty=float(qty),
                side=OrderSide.BUY,
                time_in_force=TimeInForce.DAY,
                order_class="bracket",
                stop_loss=StopLossRequest(stop_price=float(stop_price)),
                client_order_id=client_order_id,
            )

        order = self.client.submit_order(order_data)
        return str(order.id)

    def submit_exit(self, symbol: str, qty: float, client_order_id: str) -> str:
        if qty is None or float(qty) <= 0:
            raise ValueError(f"refusing to submit a non-positive exit for {symbol}: {qty}")

        order_data = MarketOrderRequest(
            symbol=symbol,
            qty=float(qty),
            side=OrderSide.SELL,
            time_in_force=TimeInForce.GTC if "/" in symbol else TimeInForce.DAY,
            client_order_id=client_order_id,
        )
        order = self.client.submit_order(order_data)
        return str(order.id)

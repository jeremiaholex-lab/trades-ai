"""Alpaca broker wrapper: the only place that places orders.

Paper is the default. Live requires both `mode: live` and the environment
variable ALPACA_LIVE_CONFIRM=I_UNDERSTAND, which the user sets by hand.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass

from trades_ai.config import Settings

try:  # alpaca-py is a hard dependency, but keep import errors readable
    from alpaca.trading.enums import OrderClass, OrderSide, TimeInForce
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
            if not settings.api_key or not settings.secret_key:
                raise RuntimeError(
                    "missing Alpaca keys: put ALPACA_API_KEY and ALPACA_SECRET_KEY "
                    "in .env (copy .env.example) or the environment"
                )
            from alpaca.trading.client import TradingClient

            client = TradingClient(
                settings.api_key,
                settings.secret_key,
                paper=(settings.mode == "paper"),
            )
        self.client = client

    def account_equity(self) -> float:
        return float(self.client.get_account().equity)

    def available_cash(self) -> float:
        """Cash the account can actually spend. Never assume it equals equity."""
        cash = getattr(self.client.get_account(), "cash", None)
        if cash in (None, ""):
            raise RuntimeError("broker did not report cash; refusing to size on a guess")
        return float(cash)

    def day_pnl(self) -> float:
        """Today's P&L. Raises when the broker does not report last_equity.

        Returning 0.0 here would silently disable the daily loss limit, so this
        fails closed instead: a cycle that cannot measure the loss does not trade.
        """
        return self.day_pnl_with(self.client.get_account)

    def day_pnl_with(self, account_getter) -> float:
        account = account_getter()
        last = getattr(account, "last_equity", None)
        if last in (None, ""):
            raise RuntimeError(
                "broker did not report last_equity; refusing to guess the daily P&L"
            )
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

    def open_order_symbols(self) -> set[str]:
        """Symbols with an order still working, so we never double-submit.

        A broker error propagates. An empty set is a fact callers act on: it can
        re-submit an entry, reconcile a still-held position as a closed fill, and
        flag a protected position as unprotected. So this fails closed instead of
        turning a failed lookup into "nothing is working".
        """
        from alpaca.trading.enums import QueryOrderStatus
        from alpaca.trading.requests import GetOrdersRequest

        orders = self.client.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN))
        return {str(o.symbol) for o in orders}

    def submit_entry(self, symbol: str, qty: float, stop_price: float, client_order_id: str) -> str:
        self._guard_qty(symbol, qty)
        self._guard_stop(symbol, stop_price)

        is_crypto = "/" in symbol
        if is_crypto:
            # Alpaca crypto orders have no bracket or stop legs: the runner
            # enforces the stop client-side every cycle.
            order_data = MarketOrderRequest(
                symbol=symbol,
                qty=float(qty),
                side=OrderSide.BUY,
                time_in_force=TimeInForce.GTC,
                order_class=OrderClass.SIMPLE,
                client_order_id=client_order_id,
            )
        else:
            # OTO (one-triggers-other) = buy, then protect with a stop. A bracket
            # order is not usable here: alpaca-py requires a take-profit leg and
            # this bot has no price target, it exits on a momentum signal.
            # GTC so the protective leg survives the close: these strategies hold
            # for weeks, and a DAY stop would be gone at 16:00.
            order_data = MarketOrderRequest(
                symbol=symbol,
                qty=float(qty),
                side=OrderSide.BUY,
                time_in_force=TimeInForce.GTC,
                order_class=OrderClass.OTO,
                stop_loss=StopLossRequest(stop_price=float(stop_price)),
                client_order_id=client_order_id,
            )

        order = self.client.submit_order(order_data)
        return str(order.id)

    def submit_exit(self, symbol: str, qty: float, client_order_id: str) -> str:
        """Close a position. GTC, never DAY.

        A DAY exit submitted near the close expires unfilled at 16:00 and the
        position keeps its risk overnight, with the journal already holding the
        client order id so the next cycle would not resend it. GTC keeps the
        exit working until it actually fills. Alpaca accepts gtc for equities.
        """
        self._guard_qty(symbol, qty)

        order_data = MarketOrderRequest(
            symbol=symbol,
            qty=float(qty),
            side=OrderSide.SELL,
            time_in_force=TimeInForce.GTC,
            client_order_id=client_order_id,
        )
        order = self.client.submit_order(order_data)
        return str(order.id)

    # --- guards --------------------------------------------------------

    @staticmethod
    def _guard_qty(symbol: str, qty) -> None:
        if qty is None or not math.isfinite(float(qty)) or float(qty) <= 0:
            raise ValueError(f"refusing to submit a non-positive quantity for {symbol}: {qty}")

    @staticmethod
    def _guard_stop(symbol: str, stop_price) -> None:
        if stop_price is None or not math.isfinite(float(stop_price)) or float(stop_price) <= 0:
            raise ValueError(f"refusing to submit a non-finite stop for {symbol}: {stop_price}")

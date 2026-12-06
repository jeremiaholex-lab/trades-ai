"""Risk manager: the guard every order has to pass before it can reach a broker.

Fails closed. If a limit is unclear, the trade does not happen.
"""

from __future__ import annotations

from dataclasses import dataclass

from trades_ai.config import Settings

CRYPTO_QTY_DECIMALS = 6


@dataclass
class RiskDecision:
    allowed: bool
    qty: float | None
    stop_price: float
    reason: str


class RiskManager:
    """Sizes positions so one trade can never cost more than the configured risk."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def daily_halt(self, day_pnl: float, equity: float) -> bool:
        """True when today's loss has reached the daily limit: no new entries."""
        if equity <= 0:
            return True
        limit = -abs(self.settings.daily_loss_limit_pct) / 100.0 * equity
        return day_pnl <= limit

    def size(
        self,
        symbol: str,
        price: float,
        stop_price: float,
        equity: float,
        open_positions: int,
        day_pnl: float,
        held_symbols: set[str],
    ) -> RiskDecision:
        def reject(reason: str) -> RiskDecision:
            return RiskDecision(allowed=False, qty=None, stop_price=stop_price, reason=reason)

        if self.daily_halt(day_pnl, equity):
            return reject(
                f"daily loss limit reached ({day_pnl:.2f} on {equity:.2f} equity)"
            )

        if open_positions >= self.settings.max_positions:
            return reject(
                f"max positions reached ({open_positions}/{self.settings.max_positions})"
            )

        if symbol in held_symbols:
            return reject(f"{symbol} already held")

        if price <= 0:
            return reject(f"invalid price {price}")

        if stop_price <= 0:
            return reject(f"invalid stop {stop_price}")

        if stop_price >= price:
            return reject(f"stop {stop_price} is at or above entry {price}")

        risk_per_share = price - stop_price
        risk_budget = equity * self.settings.risk_per_trade_pct / 100.0
        raw_qty = risk_budget / risk_per_share

        is_crypto = "/" in symbol
        qty = round(raw_qty, CRYPTO_QTY_DECIMALS) if is_crypto else float(int(raw_qty))

        if qty <= 0:
            return reject(
                f"size rounds to zero (risk {risk_budget:.2f}, "
                f"{risk_per_share:.4f} per unit) - stop too wide for this account"
            )

        notional = qty * price
        if notional > equity:
            qty = (
                round(equity / price, CRYPTO_QTY_DECIMALS)
                if is_crypto
                else float(int(equity / price))
            )
            if qty <= 0:
                return reject("notional exceeds equity after sizing")

        return RiskDecision(
            allowed=True,
            qty=qty,
            stop_price=stop_price,
            reason=f"risk {risk_budget:.2f} over {risk_per_share:.4f} per unit",
        )

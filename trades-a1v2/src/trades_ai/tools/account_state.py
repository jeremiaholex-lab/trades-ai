"""Account state: equity, open positions, capacity - facts from the broker.

Read-only. This tool can describe the account; it cannot move money, size
anything, or override the risk manager (that separation is the point).
Daily-loss-used is only reported when the caller supplies today's realized
P&L and starting equity - otherwise it stays None (unknown, not zero).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PositionInfo:
    symbol: str
    qty: float
    avg_entry_price: float
    market_value: float


@dataclass(frozen=True)
class AccountState:
    equity: float
    positions: tuple[PositionInfo, ...]
    position_count: int
    max_positions: int | None
    has_capacity: bool | None
    daily_loss_pct_used: float | None


def build_account_state(
    broker,
    max_positions: int | None = None,
    realized_pnl_today: float | None = None,
    start_equity_today: float | None = None,
) -> AccountState:
    """Duck-typed broker: needs account_equity() and positions() returning
    objects with symbol/qty/avg_entry_price/market_value (v1 broker shape)."""
    equity = float(broker.account_equity())
    positions = tuple(
        PositionInfo(
            symbol=str(p.symbol),
            qty=float(p.qty),
            avg_entry_price=float(p.avg_entry_price),
            market_value=float(p.market_value),
        )
        for p in broker.positions()
    )
    has_capacity = None if max_positions is None else len(positions) < int(max_positions)

    daily_loss_pct_used = None
    if realized_pnl_today is not None and start_equity_today:
        daily_loss_pct_used = max(0.0, -float(realized_pnl_today) / float(start_equity_today) * 100.0)

    return AccountState(
        equity=equity,
        positions=positions,
        position_count=len(positions),
        max_positions=None if max_positions is None else int(max_positions),
        has_capacity=has_capacity,
        daily_loss_pct_used=daily_loss_pct_used,
    )

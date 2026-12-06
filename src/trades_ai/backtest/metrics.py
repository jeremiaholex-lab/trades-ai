"""Backtest metrics: the numbers that decide whether a strategy deserves money."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pandas as pd

if TYPE_CHECKING:  # avoids a circular import: engine imports metrics
    from trades_ai.backtest.engine import Trade

MAX_DRAWDOWN_LIMIT_PCT = 25.0


@dataclass
class Metrics:
    trades: int
    win_rate: float
    avg_win: float
    avg_loss: float
    expectancy_usd: float
    expectancy_r: float
    profit_factor: float
    max_drawdown_pct: float
    total_return_pct: float


def _drawdown_pct(equity_curve: pd.Series) -> float:
    if equity_curve is None or len(equity_curve) == 0:
        return 0.0
    running_max = equity_curve.cummax()
    drawdown = (equity_curve - running_max) / running_max
    return float(abs(drawdown.min()) * 100.0)


def compute_metrics(
    trades: list[Trade], equity_curve: pd.Series, starting_equity: float
) -> Metrics:
    count = len(trades)
    wins = [t.pnl for t in trades if t.pnl > 0]
    losses = [t.pnl for t in trades if t.pnl <= 0]

    win_rate = len(wins) / count if count else 0.0
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = sum(losses) / len(losses) if losses else 0.0
    expectancy_usd = (win_rate * avg_win) + ((1 - win_rate) * avg_loss) if count else 0.0

    r_values = [t.r_multiple for t in trades]
    expectancy_r = sum(r_values) / count if count else 0.0

    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    if gross_loss == 0:
        profit_factor = math.inf if gross_profit > 0 else 0.0
    else:
        profit_factor = gross_profit / gross_loss

    equity_curve = equity_curve if equity_curve is not None else pd.Series(dtype=float)
    final_equity = float(equity_curve.iloc[-1]) if len(equity_curve) else starting_equity
    total_return_pct = (
        (final_equity - starting_equity) / starting_equity * 100.0 if starting_equity else 0.0
    )

    return Metrics(
        trades=count,
        win_rate=win_rate,
        avg_win=avg_win,
        avg_loss=avg_loss,
        expectancy_usd=expectancy_usd,
        expectancy_r=expectancy_r,
        profit_factor=profit_factor,
        max_drawdown_pct=_drawdown_pct(equity_curve),
        total_return_pct=total_return_pct,
    )


def is_enabled(metrics: Metrics, min_trades: int = 1) -> bool:
    """A strategy ships only with positive expectancy and a survivable drawdown."""
    if metrics.trades < min_trades:
        return False
    return metrics.expectancy_r > 0 and metrics.max_drawdown_pct < MAX_DRAWDOWN_LIMIT_PCT

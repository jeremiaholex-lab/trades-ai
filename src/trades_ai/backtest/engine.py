"""Backtest engine: replay bars, one long position at a time, costs included.

Two honesty rules:
  * Sizing matches the live bot (1% of equity at risk), so the metrics describe
    the bot you would actually run, not a 100%-notional fantasy.
  * A stop that gaps through fills at the open, and the entry bar's own low can
    stop you out. Backtests must be able to lose the way live can.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from trades_ai.backtest.metrics import Metrics, compute_metrics
from trades_ai.config import Settings
from trades_ai.strategies.base import Strategy


@dataclass
class Trade:
    symbol: str
    entry_ts: pd.Timestamp
    entry_price: float
    exit_ts: pd.Timestamp
    exit_price: float
    qty: float
    pnl: float
    r_multiple: float
    exit_reason: str  # "stop" | "signal"


@dataclass
class BacktestResult:
    trades: list[Trade]
    equity_curve: pd.Series
    metrics: Metrics


def _cost(price: float, bps: float) -> float:
    return price * (bps / 10000.0)


def run_backtest(
    bars: pd.DataFrame,
    strategy: Strategy,
    settings: Settings,
    symbol: str,
    starting_equity: float | None = None,
) -> BacktestResult:
    """Replay bars through a long-only strategy and report what it would have made.

    Rules: a signal on a closed bar fills at the next bar's open. A bar whose low
    pierces the stop exits at the stop price, or at the open when it gapped
    through. A momentum exit fills at the next open. One position at a time.
    Costs are charged on both legs.
    """
    equity = float(starting_equity if starting_equity is not None else settings.equity)
    is_crypto = "/" in symbol
    total_cost_bps = settings.slippage_bps + (settings.crypto_fee_bps if is_crypto else 0.0)
    risk_fraction = settings.risk_per_trade_pct / 100.0

    if len(bars) == 0:
        curve = pd.Series([equity], index=pd.DatetimeIndex([], tz="UTC"))
        return BacktestResult([], curve, compute_metrics([], curve, equity))

    signals = strategy.entries(bars)
    exits = strategy.exits(bars) if hasattr(strategy, "exits") else None

    trades: list[Trade] = []
    equity_points: list[tuple[pd.Timestamp, float]] = []
    cash = equity
    position: dict | None = None

    def close_position(ts: pd.Timestamp, raw_price: float, reason: str) -> None:
        nonlocal cash, position
        assert position is not None
        exit_price = raw_price - _cost(raw_price, total_cost_bps)
        pnl_per_share = exit_price - position["entry_price"]
        pnl = pnl_per_share * position["qty"]
        cash += pnl
        trades.append(
            Trade(
                symbol=symbol,
                entry_ts=position["entry_ts"],
                entry_price=position["entry_price"],
                exit_ts=ts,
                exit_price=exit_price,
                qty=position["qty"],
                pnl=pnl,
                r_multiple=pnl_per_share / position["risk_per_share"],
                exit_reason=reason,
            )
        )
        position = None

    def stop_fill(bar) -> float:
        """The stop, or the open if the bar gapped straight through it."""
        assert position is not None
        return min(position["stop"], float(bar["open"]))

    for i in range(1, len(bars)):
        ts = bars.index[i]
        bar = bars.iloc[i]

        if position is not None:
            if bar["low"] <= position["stop"]:
                close_position(ts, stop_fill(bar), "stop")
            elif exits is not None and bool(exits.iloc[i - 1]):
                close_position(ts, float(bar["open"]), "signal")
            else:
                mark = float(bar["close"])
                equity_points.append((ts, cash + (mark - position["entry_price"]) * position["qty"]))
                continue

        if position is None and bool(signals.iloc[i - 1]):
            fill = float(bar["open"])
            fill += _cost(fill, total_cost_bps)
            stop = float(strategy.stop_price(bars, i - 1))
            risk_per_share = fill - stop
            risk_budget = cash * risk_fraction
            if fill > 0 and risk_per_share > 0 and cash > 0 and risk_budget > 0:
                # Same sizing as the live bot: risk budget / stop distance,
                # capped by the cash actually available.
                qty = min(risk_budget / risk_per_share, cash / fill)
                if qty <= 0:
                    equity_points.append((ts, cash))
                    continue
                position = {
                    "qty": qty,
                    "entry_price": fill,
                    "entry_ts": ts,
                    "stop": stop,
                    "risk_per_share": risk_per_share,
                }
                # The entry bar can stop you out on the same candle.
                if bar["low"] <= stop:
                    close_position(ts, stop, "stop")
                    equity_points.append((ts, cash))
                    continue
                equity_points.append((ts, cash))
                continue

        equity_points.append((ts, cash))

    if position is not None:
        ts = bars.index[-1]
        close_position(ts, float(bars["close"].iloc[-1]), "signal")
        if equity_points and equity_points[-1][0] == ts:
            equity_points[-1] = (ts, cash)
        else:
            equity_points.append((ts, cash))

    if not equity_points:
        equity_points = [(bars.index[-1], cash)]

    equity_curve = pd.Series(
        [p[1] for p in equity_points], index=pd.DatetimeIndex([p[0] for p in equity_points])
    )
    return BacktestResult(trades, equity_curve, compute_metrics(trades, equity_curve, equity))

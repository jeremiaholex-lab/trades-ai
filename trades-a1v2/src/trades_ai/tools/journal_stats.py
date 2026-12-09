"""Journal statistics: the system's own live track record, as facts.

Counts only order_filled events with a numeric payload pnl (same win
definition as backtest/metrics.py: pnl > 0 is a win, pnl <= 0 is a loss).
Groups by symbol, by strategy (payload["strategy"], "unknown" when the
event carries none - true for most v1 fills), and by (strategy, regime)
when a regime was journaled. Point-in-time: events after as_of are ignored.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import pandas as pd


@dataclass(frozen=True)
class StatBlock:
    trades: int
    wins: int
    losses: int
    win_rate: float
    total_pnl: float
    avg_pnl: float
    profit_factor: float


@dataclass(frozen=True)
class JournalStats:
    overall: StatBlock
    by_symbol: dict = field(default_factory=dict)
    by_strategy: dict = field(default_factory=dict)
    by_strategy_regime: dict = field(default_factory=dict)


def _block(pnls: list[float]) -> StatBlock:
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    count = len(pnls)
    gross_loss = abs(sum(losses))
    if gross_loss == 0:
        profit_factor = math.inf if sum(wins) > 0 else 0.0
    else:
        profit_factor = sum(wins) / gross_loss
    total = float(sum(pnls))
    return StatBlock(
        trades=count,
        wins=len(wins),
        losses=len(losses),
        win_rate=(len(wins) / count) if count else 0.0,
        total_pnl=total,
        avg_pnl=(total / count) if count else 0.0,
        profit_factor=profit_factor,
    )


def _parse_ts(value) -> pd.Timestamp | None:
    try:
        ts = pd.Timestamp(value)
    except (ValueError, TypeError):
        return None
    if ts is None or pd.isna(ts):
        return None
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    return ts


def compute_stats(events, as_of=None) -> JournalStats:
    """Pure stats over journal events (objects with ts/kind/symbol/payload)."""
    cutoff = _parse_ts(as_of) if as_of is not None else None
    overall: list[float] = []
    by_symbol: dict[str, list[float]] = {}
    by_strategy: dict[str, list[float]] = {}
    by_regime: dict[tuple[str, str], list[float]] = {}

    for event in events or []:
        if getattr(event, "kind", None) != "order_filled":
            continue
        if cutoff is not None:
            ts = _parse_ts(getattr(event, "ts", None))
            if ts is not None and ts > cutoff:
                continue
        payload = getattr(event, "payload", None) or {}
        try:
            pnl = float(payload.get("pnl"))
        except (TypeError, ValueError):
            continue
        symbol = str(getattr(event, "symbol", ""))
        strategy = str(payload.get("strategy") or "unknown")
        overall.append(pnl)
        by_symbol.setdefault(symbol, []).append(pnl)
        by_strategy.setdefault(strategy, []).append(pnl)
        regime = payload.get("regime")
        if regime:
            by_regime.setdefault((strategy, str(regime)), []).append(pnl)

    return JournalStats(
        overall=_block(overall),
        by_symbol={k: _block(v) for k, v in sorted(by_symbol.items())},
        by_strategy={k: _block(v) for k, v in sorted(by_strategy.items())},
        by_strategy_regime={k: _block(v) for k, v in sorted(by_regime.items())},
    )


def stats_from_journal(journal, as_of=None) -> JournalStats:
    """Adapter over a v1-style Journal (events() -> all events)."""
    return compute_stats(journal.events(), as_of=as_of)

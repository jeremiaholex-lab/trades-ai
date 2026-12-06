"""Trend pullback: buy a dip in an uptrend once it reclaims the fast average."""

from __future__ import annotations

import pandas as pd

from trades_ai.strategies.base import atr


class PullbackStrategy:
    """Long when price is above the slow SMA (uptrend), the bar dips to or below
    the fast SMA, and the close is back above it.

    Stop goes below the lowest low of the recent bars, minus a small buffer.
    """

    def __init__(self, sma_fast: int = 20, sma_slow: int = 50, buffer_pct: float = 0.005):
        self.sma_fast = sma_fast
        self.sma_slow = sma_slow
        self.buffer_pct = buffer_pct
        self.name = "pullback"

    def entries(self, bars: pd.DataFrame) -> pd.Series:
        if len(bars) < self.sma_slow:
            return pd.Series(False, index=bars.index)

        fast = bars["close"].rolling(self.sma_fast).mean()
        slow = bars["close"].rolling(self.sma_slow).mean()

        uptrend = bars["close"] > slow
        dipped = bars["low"] <= fast
        reclaimed = bars["close"] > fast

        signal = uptrend & dipped & reclaimed & slow.notna() & fast.notna()
        return signal.fillna(False).astype(bool)

    def stop_price(self, bars: pd.DataFrame, i: int) -> float:
        window = bars["low"].iloc[max(0, i - 4) : i + 1]
        recent_low = float(window.min())
        return round(max(recent_low * (1 - self.buffer_pct), 0.01), 6)

    def exits(self, bars: pd.DataFrame) -> pd.Series:
        """Leave when the uptrend breaks: a close below the slow average."""
        slow = bars["close"].rolling(self.sma_slow).mean()
        return ((bars["close"] < slow) & slow.notna()).fillna(False).astype(bool)

"""Breakout momentum: buy a close above the prior N-bar high."""

from __future__ import annotations

import pandas as pd

from trades_ai.strategies.base import atr, prior_high


class BreakoutStrategy:
    """Long when the bar closes above the highest high of the prior lookback bars.

    Stop sits `atr_stop_mult` average true ranges below the close, with a small
    floor so a collapsed ATR cannot put the stop at the entry price.
    """

    def __init__(self, lookback: int = 20, atr_stop_mult: float = 2.0, min_stop_pct: float = 0.01):
        self.lookback = lookback
        self.atr_stop_mult = atr_stop_mult
        self.min_stop_pct = min_stop_pct
        self.name = "breakout"

    def entries(self, bars: pd.DataFrame) -> pd.Series:
        if len(bars) <= self.lookback:
            return pd.Series(False, index=bars.index)

        window_high = prior_high(bars, self.lookback)
        signal = (bars["close"] > window_high) & window_high.notna()
        return signal.fillna(False).astype(bool)

    def stop_price(self, bars: pd.DataFrame, i: int) -> float:
        close = float(bars["close"].iloc[i])
        a = float(atr(bars, 14).iloc[i])
        floor_distance = close * self.min_stop_pct
        distance = max(a * self.atr_stop_mult, floor_distance)
        return round(max(close - distance, 0.01), 6)

    def exits(self, bars: pd.DataFrame) -> pd.Series:
        """Leave when momentum is gone: a close below the fast average."""
        fast = bars["close"].rolling(self.lookback).mean()
        return ((bars["close"] < fast) & fast.notna()).fillna(False).astype(bool)

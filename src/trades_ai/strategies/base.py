"""Strategy interface: every strategy reads bars and emits long entries + stops."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

import pandas as pd


@runtime_checkable
class Strategy(Protocol):
    """A long-only strategy.

    entries(bars) -> boolean Series aligned to bars.index; True on the bar whose
    close triggers an entry (the fill happens at the next bar's open).
    stop_price(bars, i) -> the protective stop for an entry signalled at bar i.
    exits(bars) -> boolean Series; True on a closed bar where the move is over and
    the position should be closed at the next open.
    """

    name: str

    def entries(self, bars: pd.DataFrame) -> pd.Series: ...

    def stop_price(self, bars: pd.DataFrame, i: int) -> float: ...

    def exits(self, bars: pd.DataFrame) -> pd.Series: ...


def atr(bars: pd.DataFrame, period: int = 14) -> pd.Series:
    """Average true range over `period` bars."""
    high, low, close = bars["high"], bars["low"], bars["close"]
    prev_close = close.shift(1)
    true_range = pd.concat(
        [high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1
    ).max(axis=1)
    return true_range.rolling(period, min_periods=1).mean()


def prior_high(bars: pd.DataFrame, lookback: int) -> pd.Series:
    """Highest high of the `lookback` bars strictly before each bar."""
    return bars["high"].shift(1).rolling(lookback).max()

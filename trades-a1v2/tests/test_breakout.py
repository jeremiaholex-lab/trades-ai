import pandas as pd
import pytest

from trades_ai.strategies.breakout import BreakoutStrategy


def make_bars(highs, closes=None, lows=None, opens=None):
    n = len(highs)
    closes = closes or highs
    lows = lows or [min(h, c) for h, c in zip(highs, closes)]
    opens = opens or closes
    idx = pd.date_range("2026-01-01", periods=n, freq="D", tz="UTC")
    return pd.DataFrame(
        {
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": [1000] * n,
        },
        index=idx,
    )


def test_fires_only_on_the_breakout_bar():
    # 30 flat bars around 100, then a bar that closes above the range high.
    highs = [101.0] * 30 + [106.0]
    closes = [100.0] * 30 + [105.0]
    bars = make_bars(highs, closes)

    entries = BreakoutStrategy(lookback=20).entries(bars)

    triggered = list(entries[entries].index)
    assert triggered == [bars.index[-1]]
    assert not entries.iloc[:-1].any()


def test_silent_in_a_choppy_range():
    # Oscillating bars, never closing above the prior 20-bar high.
    highs = [100.0 + (i % 5) for i in range(60)]
    closes = [99.0 + (i % 5) for i in range(60)]
    bars = make_bars(highs, closes)

    entries = BreakoutStrategy(lookback=20).entries(bars)

    assert not entries.any()


def test_entry_needs_enough_history():
    bars = make_bars([101.0, 102.0, 103.0], [100.0, 101.0, 102.0])
    entries = BreakoutStrategy(lookback=20).entries(bars)
    assert not entries.any()


def test_stop_price_is_below_close_and_positive():
    highs = [101.0] * 30 + [106.0]
    closes = [100.0] * 30 + [105.0]
    bars = make_bars(highs, closes)

    strategy = BreakoutStrategy(lookback=20, atr_stop_mult=2.0)
    stop = strategy.stop_price(bars, len(bars) - 1)

    assert 0 < stop < bars["close"].iloc[-1]

def test_exit_when_close_falls_below_the_fast_average():
    # 30 bars rising, then a sharp drop below the 20-bar average.
    closes = [100.0 + i for i in range(30)] + [100.0]
    highs = [c + 1 for c in closes]
    bars = make_bars(highs, closes)

    exit_signal = BreakoutStrategy(lookback=20).exits(bars)

    assert bool(exit_signal.iloc[-1]) is True
    assert not exit_signal.iloc[:-1].any()


def test_no_exit_while_price_stays_above_the_fast_average():
    closes = [100.0 + i for i in range(40)]
    bars = make_bars([c + 1 for c in closes], closes)

    assert not BreakoutStrategy(lookback=20).exits(bars).any()

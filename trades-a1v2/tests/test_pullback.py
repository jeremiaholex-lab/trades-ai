import pandas as pd

from trades_ai.strategies.pullback import PullbackStrategy


def make_bars(closes, highs=None, lows=None):
    n = len(closes)
    highs = highs or [c + 1 for c in closes]
    lows = lows or [c - 1 for c in closes]
    idx = pd.date_range("2026-01-01", periods=n, freq="D", tz="UTC")
    return pd.DataFrame(
        {
            "open": closes,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": [1000] * n,
        },
        index=idx,
    )


def test_fires_when_uptrend_dips_and_reclaims_fast_sma():
    # 55-bar gentle uptrend: close 100 -> 116.2, SMA20 ~ 113.3, SMA50 ~ 108.9.
    # The final bar undercuts the fast average (low 112.5) and closes above it
    # (114.0), while the slow average stays well below: an uptrend pullback.
    closes = [100.0 + 0.3 * i for i in range(55)] + [114.0]
    lows = [c - 1.0 for c in closes]
    lows[-1] = 112.5
    bars = make_bars(closes, lows=lows)

    strategy = PullbackStrategy(sma_fast=20, sma_slow=50)
    entries = strategy.entries(bars)

    # The slow average needs 50 bars before the rule can evaluate at all.
    assert not entries.iloc[:50].any()
    assert entries.iloc[-1]


def test_silent_in_a_downtrend():
    closes = [120.0 - i for i in range(80)]
    bars = make_bars(closes)

    entries = PullbackStrategy().entries(bars)

    assert not entries.any()


def test_silent_without_a_dip():
    closes = [50.0 + i for i in range(80)]
    bars = make_bars(closes)

    entries = PullbackStrategy().entries(bars)

    # Never dips to the fast average, so no pullback entry.
    assert not entries.any()


def test_stop_is_below_entry_and_positive():
    closes = [50.0 + i for i in range(80)]
    bars = make_bars(closes)
    strategy = PullbackStrategy()

    stop = strategy.stop_price(bars, len(bars) - 1)

    assert 0 < stop < bars["close"].iloc[-1]

def test_exit_when_close_drops_below_slow_average():
    closes = [50.0 + i for i in range(60)] + [40.0]
    bars = make_bars(closes)

    exit_signal = PullbackStrategy(sma_fast=20, sma_slow=50).exits(bars)

    assert bool(exit_signal.iloc[-1]) is True
    assert not exit_signal.iloc[:-1].any()

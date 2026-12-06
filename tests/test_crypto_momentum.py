import pandas as pd

from trades_ai.strategies.crypto_momentum import CryptoMomentumStrategy


def make_bars(highs, closes):
    n = len(highs)
    idx = pd.date_range("2026-01-01", periods=n, freq="D", tz="UTC")
    return pd.DataFrame(
        {
            "open": closes,
            "high": highs,
            "low": [min(h, c) for h, c in zip(highs, closes)],
            "close": closes,
            "volume": [1000] * n,
        },
        index=idx,
    )


def test_fires_on_breakout_bar_only():
    highs = [101.0] * 25 + [104.0]
    closes = [100.0] * 25 + [103.0]
    bars = make_bars(highs, closes)

    entries = CryptoMomentumStrategy(lookback=20).entries(bars)

    assert list(entries[entries].index) == [bars.index[-1]]


def test_silent_without_new_high():
    highs = [100.0 + (i % 7) for i in range(40)]
    closes = [99.0 + (i % 7) for i in range(40)]
    bars = make_bars(highs, closes)

    entries = CryptoMomentumStrategy(lookback=20).entries(bars)

    assert not entries.any()


def test_name_and_stop():
    highs = [101.0] * 25 + [104.0]
    closes = [100.0] * 25 + [103.0]
    bars = make_bars(highs, closes)
    strategy = CryptoMomentumStrategy(lookback=20)

    assert strategy.name == "crypto_momentum"
    stop = strategy.stop_price(bars, len(bars) - 1)
    assert 0 < stop < bars["close"].iloc[-1]

def test_exit_when_close_drops_below_fast_average():
    closes = [100.0 + i for i in range(30)] + [95.0]
    bars = make_bars([c + 1 for c in closes], closes)

    exit_signal = CryptoMomentumStrategy(lookback=20).exits(bars)

    assert bool(exit_signal.iloc[-1]) is True
    assert not exit_signal.iloc[:-1].any()

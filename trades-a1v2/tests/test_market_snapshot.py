"""Market snapshot: regime labels, derived features, point-in-time purity."""

import math

import pandas as pd
import pytest

from trades_ai.tools.market_snapshot import (
    REGIME_HIGH_VOL,
    REGIME_RANGE,
    REGIME_TREND_DOWN,
    REGIME_TREND_UP,
    REGIME_UNKNOWN,
    classify_regime,
    compute_snapshot,
)


def _bars(closes, half_range=0.005):
    closes = [float(c) for c in closes]
    idx = pd.date_range("2026-01-01", periods=len(closes), freq="D", tz="UTC")
    return pd.DataFrame(
        {
            "open": closes,
            "high": [c * (1 + half_range) for c in closes],
            "low": [c * (1 - half_range) for c in closes],
            "close": closes,
            "volume": [1000.0] * len(closes),
        },
        index=idx,
    )


def test_trend_up_regime():
    closes = [100 * (1.005 ** i) for i in range(60)]
    snap = compute_snapshot("SPY", _bars(closes))
    assert snap.regime == REGIME_TREND_UP
    assert snap.ret_20d is not None and snap.ret_20d > 0.03
    assert snap.slope_20d_per_day is not None and snap.slope_20d_per_day > 0.002
    assert snap.bars_used == 60
    assert snap.close == pytest.approx(closes[-1])


def test_trend_down_regime():
    closes = [100 * (0.995 ** i) for i in range(60)]
    snap = compute_snapshot("SPY", _bars(closes))
    assert snap.regime == REGIME_TREND_DOWN
    assert snap.ret_20d is not None and snap.ret_20d < -0.03


def test_range_regime_flat():
    snap = compute_snapshot("SPY", _bars([100.0] * 60))
    assert snap.regime == REGIME_RANGE
    assert snap.ret_20d == pytest.approx(0.0)


def test_high_vol_regime_outranks_trend():
    calm = [100 + 0.05 * math.sin(i) for i in range(80)]
    volatile = []
    price = 100.0
    for i in range(20):
        price *= 1.10 if i % 2 == 0 else 0.90
        volatile.append(price)
    closes = calm + volatile
    snap = compute_snapshot("BTC/USD", _bars(closes, half_range=0.03))
    assert snap.atr_pct_percentile is not None
    assert snap.atr_pct_percentile >= 0.85
    assert snap.regime == REGIME_HIGH_VOL


def test_short_history_is_unknown():
    snap = compute_snapshot("SPY", _bars([100, 101, 102, 103, 104]))
    assert snap.regime == REGIME_UNKNOWN
    assert snap.ret_20d is None
    assert snap.slope_20d_per_day is None


def test_point_in_time_future_bars_ignored():
    closes = [100 * (1.005 ** i) for i in range(80)]
    bars = _bars(closes)
    as_of = bars.index[49]
    snap_at_asof = compute_snapshot("SPY", bars, as_of=as_of)
    snap_truncated = compute_snapshot("SPY", bars.iloc[:50])
    assert snap_at_asof == snap_truncated
    assert snap_at_asof.bars_used == 50
    assert snap_at_asof.close == pytest.approx(closes[49])


def test_deterministic_same_input_same_output():
    bars = _bars([100 * (1.002 ** i) for i in range(60)])
    assert compute_snapshot("QQQ", bars) == compute_snapshot("QQQ", bars)


def test_classify_regime_rules():
    assert classify_regime(0.003, 0.05, 0.01, 0.5) == REGIME_TREND_UP
    assert classify_regime(-0.003, -0.05, 0.01, 0.5) == REGIME_TREND_DOWN
    assert classify_regime(0.003, 0.05, 0.06, 0.9) == REGIME_HIGH_VOL
    assert classify_regime(0.0, 0.0, 0.01, 0.5) == REGIME_RANGE
    assert classify_regime(None, None, None, None) == REGIME_UNKNOWN
    # zero ATR must never read as high-vol (flat series edge)
    assert classify_regime(0.0, 0.0, 0.0, 1.0) == REGIME_RANGE


def test_empty_bars_rejected():
    with pytest.raises(ValueError):
        compute_snapshot("SPY", pd.DataFrame(columns=["close"]))

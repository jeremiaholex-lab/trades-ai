"""Market snapshot + regime label: deterministic facts about one symbol.

Point-in-time contract: compute_snapshot only ever uses bars whose timestamp
is <= as_of (when given), so replaying history cannot leak the future.
The live adapter (snapshot_for_symbol) fetches via MarketData, which is
inherently "now" - point-in-time guarantees apply to the pure core.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

REGIME_TREND_UP = "TREND_UP"
REGIME_TREND_DOWN = "TREND_DOWN"
REGIME_RANGE = "RANGE"
REGIME_HIGH_VOL = "HIGH_VOL"
REGIME_UNKNOWN = "UNKNOWN"

ATR_WINDOW = 14
SLOPE_WINDOW = 20
HIGH_WINDOW = 20
HIGH_VOL_PERCENTILE = 0.85
TREND_SLOPE_PER_DAY = 0.002  # 0.2% per day, log-close regression slope
TREND_MOMENTUM_20 = 0.03  # 3% over 20 bars


@dataclass(frozen=True)
class MarketSnapshot:
    symbol: str
    as_of: str
    close: float
    bars_used: int
    ret_5d: float | None
    ret_20d: float | None
    atr_14: float | None
    atr_pct: float | None
    atr_pct_percentile: float | None
    dist_to_20d_high_pct: float | None
    slope_20d_per_day: float | None
    regime: str


def classify_regime(
    slope_20d_per_day: float | None,
    ret_20d: float | None,
    atr_pct: float | None,
    atr_pct_percentile: float | None,
) -> str:
    """Deterministic regime rules. HIGH_VOL outranks trend: in a volatility
    spike, trend reads are not tradable in this system's menu anyway."""
    if (
        atr_pct is not None
        and atr_pct > 0
        and atr_pct_percentile is not None
        and atr_pct_percentile >= HIGH_VOL_PERCENTILE
    ):
        return REGIME_HIGH_VOL
    if slope_20d_per_day is None or ret_20d is None:
        return REGIME_UNKNOWN
    if slope_20d_per_day >= TREND_SLOPE_PER_DAY and ret_20d >= TREND_MOMENTUM_20:
        return REGIME_TREND_UP
    if slope_20d_per_day <= -TREND_SLOPE_PER_DAY and ret_20d <= -TREND_MOMENTUM_20:
        return REGIME_TREND_DOWN
    return REGIME_RANGE


def _ret(closes: pd.Series, n: int) -> float | None:
    if len(closes) <= n:
        return None
    prev = float(closes.iloc[-1 - n])
    if prev == 0:
        return None
    return float(closes.iloc[-1]) / prev - 1.0


def compute_snapshot(symbol: str, bars: pd.DataFrame, as_of=None) -> MarketSnapshot:
    """Pure snapshot from a bars DataFrame (open/high/low/close/volume,
    DatetimeIndex or RangeIndex). Only rows at or before as_of are used."""
    if bars is None or len(bars) == 0 or "close" not in bars.columns:
        raise ValueError(f"no usable bars for {symbol}")

    df = bars.sort_index()
    for col in ("open", "high", "low", "close", "volume"):
        if col not in df.columns:
            df[col] = df["close"] if col != "volume" else 0.0
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["close"])

    if as_of is not None:
        cutoff = pd.Timestamp(as_of)
        if cutoff.tzinfo is None:
            cutoff = cutoff.tz_localize("UTC")
        if isinstance(df.index, pd.DatetimeIndex):
            df = df[df.index <= cutoff]
    if len(df) == 0:
        raise ValueError(f"no bars for {symbol} at or before {as_of}")

    closes = df["close"]
    close_last = float(closes.iloc[-1])
    last_ts = df.index[-1]
    as_of_str = last_ts.isoformat() if hasattr(last_ts, "isoformat") else str(last_ts)

    prev_close = closes.shift(1)
    true_range = pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - prev_close).abs(),
            (df["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    atr_series = true_range.rolling(ATR_WINDOW).mean()
    atr_last = atr_series.iloc[-1]
    atr_14 = float(atr_last) if pd.notna(atr_last) else None
    atr_pct = atr_14 / close_last if atr_14 is not None and close_last > 0 else None

    atr_pct_series = (atr_series / closes).dropna()
    if atr_pct is not None and len(atr_pct_series) > 0:
        # Mid-rank percentile: ties count half, so a constant series reads
        # ~0.5 instead of a spurious 1.0.
        values = atr_pct_series.to_numpy(dtype=float)
        less = float((values < atr_pct).sum())
        equal = float((values == atr_pct).sum())
        atr_pct_percentile = (less + 0.5 * equal) / len(values)
    else:
        atr_pct_percentile = None

    slope = None
    if len(closes) >= SLOPE_WINDOW:
        y = np.log(closes.iloc[-SLOPE_WINDOW:].to_numpy(dtype=float))
        if np.all(np.isfinite(y)):
            slope = float(np.polyfit(np.arange(SLOPE_WINDOW), y, 1)[0])

    dist_high = None
    if len(df) >= HIGH_WINDOW:
        recent_high = float(df["high"].iloc[-HIGH_WINDOW:].max())
        if recent_high > 0:
            dist_high = close_last / recent_high - 1.0

    ret_20d = _ret(closes, 20)
    regime = classify_regime(slope, ret_20d, atr_pct, atr_pct_percentile)

    return MarketSnapshot(
        symbol=symbol,
        as_of=as_of_str,
        close=close_last,
        bars_used=int(len(df)),
        ret_5d=_ret(closes, 5),
        ret_20d=ret_20d,
        atr_14=atr_14,
        atr_pct=atr_pct,
        atr_pct_percentile=atr_pct_percentile,
        dist_to_20d_high_pct=dist_high,
        slope_20d_per_day=slope,
        regime=regime,
    )


def snapshot_for_symbol(market, symbol: str, as_of=None, lookback_days: int = 120) -> MarketSnapshot:
    """Live adapter: fetch bars through MarketData and snapshot 'now'.
    For historical replay use compute_snapshot with historical bars."""
    bars = market.bars(symbol, lookback_days=lookback_days)
    return compute_snapshot(symbol, bars, as_of=as_of)

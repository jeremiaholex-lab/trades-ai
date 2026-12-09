"""Scanner: deterministic ranking, hazard penalty, tie-breaks, live adapter."""

from types import SimpleNamespace

import pandas as pd

from trades_ai.tools.market_snapshot import REGIME_TREND_UP, MarketSnapshot
from trades_ai.tools.scanner import ScanEntry, rank_candidates, scan_universe


def _snap(symbol, ret_20d, atr_pct, close=100.0):
    return MarketSnapshot(
        symbol=symbol,
        as_of="2026-01-01T00:00:00+00:00",
        close=close,
        bars_used=60,
        ret_5d=None,
        ret_20d=ret_20d,
        atr_pct=atr_pct,
        atr_14=None if atr_pct is None else atr_pct * close,
        atr_pct_percentile=0.5,
        dist_to_20d_high_pct=None,
        slope_20d_per_day=None,
        regime=REGIME_TREND_UP,
    )


def test_ranking_vol_adj_and_hazard_penalty():
    strong = ScanEntry("AAA", _snap("AAA", 0.10, 0.02), avg_dollar_volume_20d=1e9)
    weak = ScanEntry("BBB", _snap("BBB", 0.02, 0.02), avg_dollar_volume_20d=1e6)
    strong_but_hazard = ScanEntry(
        "CCC", _snap("CCC", 0.10, 0.02), avg_dollar_volume_20d=1e9, news_hazard=True
    )
    ranked = rank_candidates([weak, strong_but_hazard, strong])
    assert [c.symbol for c in ranked] == ["AAA", "CCC", "BBB"]
    assert ranked[0].score > ranked[1].score > ranked[2].score
    assert ranked[1].news_hazard is True


def test_deterministic_and_symbol_tiebreak():
    a = ScanEntry("ZZZ", _snap("ZZZ", 0.05, 0.02), avg_dollar_volume_20d=1e8)
    b = ScanEntry("AAA", _snap("AAA", 0.05, 0.02), avg_dollar_volume_20d=1e8)
    first = rank_candidates([a, b])
    second = rank_candidates([b, a])
    assert first == second
    assert [c.symbol for c in first] == ["AAA", "ZZZ"]


def _bars(closes):
    idx = pd.date_range("2026-01-01", periods=len(closes), freq="D", tz="UTC")
    return pd.DataFrame(
        {
            "open": closes,
            "high": [c * 1.005 for c in closes],
            "low": [c * 0.995 for c in closes],
            "close": closes,
            "volume": [10000.0] * len(closes),
        },
        index=idx,
    )


class _FakeMarket:
    def __init__(self, bars_by_symbol):
        self.bars_by_symbol = bars_by_symbol

    def bars(self, symbol, lookback_days=365):
        return self.bars_by_symbol[symbol]


def test_scan_universe_ranks_and_skips_missing():
    settings = SimpleNamespace(universe_stocks=["SPY", "TSLA"], universe_crypto=["BTC/USD"])
    market = _FakeMarket(
        {
            "SPY": _bars([100 * (1.002 ** i) for i in range(60)]),
            "BTC/USD": _bars([100 * (1.01 ** i) for i in range(60)]),
            # TSLA intentionally absent -> KeyError inside adapter -> skipped
        }
    )
    ranked = scan_universe(settings, market)
    assert [c.symbol for c in ranked] == ["BTC/USD", "SPY"]
    assert ranked[0].momentum_20d > ranked[1].momentum_20d


def test_scan_universe_hazard_flag_from_context():
    settings = SimpleNamespace(universe_stocks=["SPY"], universe_crypto=[])
    market = _FakeMarket({"SPY": _bars([100 * (1.005 ** i) for i in range(60)])})
    ranked = scan_universe(settings, market, hazards={"SPY": True})
    assert ranked[0].news_hazard is True
    assert ranked[0].score < 1.0

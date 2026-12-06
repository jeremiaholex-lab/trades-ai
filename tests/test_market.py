import pandas as pd
import pytest

from trades_ai.config import Settings
from trades_ai.data.market import MarketData


@pytest.fixture
def settings():
    return Settings(mode="paper", equity=100000.0)


def test_is_crypto():
    assert MarketData.is_crypto("BTC/USD") is True
    assert MarketData.is_crypto("AAPL") is False


def test_bars_shape_and_cache(tmp_path, monkeypatch, settings):
    calls = []

    def fake_fetch(self, symbol, start, end, timeframe="1Day"):
        calls.append(symbol)
        return pd.DataFrame(
            {"open": [1.0], "high": [2.0], "low": [0.5], "close": [1.5], "volume": [10]},
            index=pd.DatetimeIndex([pd.Timestamp("2026-01-02", tz="UTC")]),
        )

    monkeypatch.setattr(MarketData, "_fetch", fake_fetch)
    md = MarketData(settings, cache_dir=tmp_path)
    df = md.bars("AAPL")
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert df.index.is_monotonic_increasing
    md.bars("AAPL")
    assert calls == ["AAPL"]


def test_cache_path_sanitizes_crypto_symbol(tmp_path, monkeypatch, settings):
    def fake_fetch(self, symbol, start, end, timeframe="1Day"):
        return pd.DataFrame(
            {"open": [1.0], "high": [2.0], "low": [0.5], "close": [1.5], "volume": [10]},
            index=pd.DatetimeIndex([pd.Timestamp("2026-01-02", tz="UTC")]),
        )

    monkeypatch.setattr(MarketData, "_fetch", fake_fetch)
    md = MarketData(settings, cache_dir=tmp_path)
    md.bars("BTC/USD")
    files = [p.name for p in tmp_path.iterdir()]
    assert files, "expected a cache file"
    assert all("/" not in name for name in files)


def test_the_requested_timeframe_reaches_the_fetch(tmp_path, monkeypatch, settings):
    """The bug this guards: the cache key said 1Hour while the fetch returned
    daily bars, because _fetch read settings instead of the argument."""
    seen = []

    def fake_fetch(self, symbol, start, end, timeframe="1Day"):
        seen.append(timeframe)
        return pd.DataFrame(
            {"open": [1.0], "high": [2.0], "low": [0.5], "close": [1.5], "volume": [10]},
            index=pd.DatetimeIndex([pd.Timestamp("2026-01-02", tz="UTC")]),
        )

    monkeypatch.setattr(MarketData, "_fetch", fake_fetch)
    md = MarketData(settings, cache_dir=tmp_path)
    md.bars("AAPL", timeframe="1Hour")

    assert seen == ["1Hour"]
    assert [p.name for p in tmp_path.iterdir()] == ["AAPL_1Hour_365d_iex.csv"]


def test_the_cache_key_never_lies_about_its_contents(tmp_path, monkeypatch, settings):
    """Two timeframes must not share a cache entry."""
    def fake_fetch(self, symbol, start, end, timeframe="1Day"):
        return pd.DataFrame(
            {"open": [1.0], "high": [2.0], "low": [0.5], "close": [1.5], "volume": [10]},
            index=pd.DatetimeIndex([pd.Timestamp("2026-01-02", tz="UTC")]),
        )

    monkeypatch.setattr(MarketData, "_fetch", fake_fetch)
    md = MarketData(settings, cache_dir=tmp_path)
    md.bars("AAPL", timeframe="1Day")
    md.bars("AAPL", timeframe="1Hour")

    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["AAPL_1Day_365d_iex.csv", "AAPL_1Hour_365d_iex.csv"]


def test_timeframe_falls_back_to_settings_then_daily(tmp_path, monkeypatch, settings):
    seen = []

    def fake_fetch(self, symbol, start, end, timeframe="1Day"):
        seen.append(timeframe)
        return pd.DataFrame(
            {"open": [1.0], "high": [2.0], "low": [0.5], "close": [1.5], "volume": [10]},
            index=pd.DatetimeIndex([pd.Timestamp("2026-01-02", tz="UTC")]),
        )

    monkeypatch.setattr(MarketData, "_fetch", fake_fetch)
    md = MarketData(settings, cache_dir=tmp_path)
    md.bars("AAPL")
    assert seen == ["1Day"]

    settings.schedule = {"timeframe": "15Min"}
    md.bars("MSFT")
    assert seen == ["1Day", "15Min"]

    # An explicit argument still beats the setting.
    md.bars("NVDA", timeframe="1Day")
    assert seen == ["1Day", "15Min", "1Day"]


def test_an_unknown_timeframe_is_an_error_not_a_silent_downgrade(tmp_path, settings):
    md = MarketData(settings, cache_dir=tmp_path)
    with pytest.raises(ValueError, match="unknown timeframe"):
        md.bars("AAPL", timeframe="7Min")

def test_stock_requests_use_the_configured_feed(settings):
    from datetime import datetime, timezone

    captured = {}

    class FakeClient:
        def get_stock_bars(self, request):
            captured["feed"] = request.feed
            raise RuntimeError("stop after capturing")

    settings.stock_feed = "iex"
    md = MarketData(settings)
    md._client = lambda crypto: FakeClient()

    with pytest.raises(RuntimeError, match="stop after capturing"):
        md._fetch("SPY", datetime(2026, 1, 1, tzinfo=timezone.utc), datetime(2026, 2, 1, tzinfo=timezone.utc))

    assert captured["feed"].value == "iex"

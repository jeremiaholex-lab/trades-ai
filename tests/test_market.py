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

    def fake_fetch(self, symbol, start, end):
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
    def fake_fetch(self, symbol, start, end):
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

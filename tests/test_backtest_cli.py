import pandas as pd
import pytest

from trades_ai.backtest.engine import BacktestResult, Trade
from trades_ai.backtest.metrics import Metrics
from trades_ai.runner.main import main


def make_bars(n=60):
    closes = [100.0 + (i % 10) for i in range(n)]
    idx = pd.date_range("2026-01-01", periods=n, freq="D", tz="UTC")
    return pd.DataFrame(
        {
            "open": closes,
            "high": [c + 1 for c in closes],
            "low": [c - 1 for c in closes],
            "close": closes,
            "volume": [1000] * n,
        },
        index=idx,
    )


class FakeMarketData:
    def __init__(self, *args, **kwargs):
        pass

    def bars(self, symbol, timeframe="1Day", lookback_days=365):
        return make_bars()


def test_backtest_command_prints_a_readable_row(monkeypatch, capsys):
    monkeypatch.setattr("trades_ai.runner.main.MarketData", FakeMarketData)

    code = main(["backtest", "--strategy", "breakout", "--symbol", "SPY", "--years", "1"])

    out = capsys.readouterr().out
    assert code == 0
    assert "breakout" in out
    assert "SPY" in out
    assert "enabled=" in out


def test_unknown_strategy_is_a_usage_error(monkeypatch, capsys):
    monkeypatch.setattr("trades_ai.runner.main.MarketData", FakeMarketData)

    with pytest.raises(SystemExit):
        main(["backtest", "--strategy", "moon_shot", "--symbol", "SPY", "--years", "1"])

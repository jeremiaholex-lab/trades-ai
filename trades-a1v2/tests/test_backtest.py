import pandas as pd
import pytest

from trades_ai.backtest.engine import Trade, run_backtest
from trades_ai.config import Settings


class ScriptedStrategy:
    """Fires entries at the bars we name, with a fixed stop distance."""

    name = "scripted"

    def __init__(self, entry_bars: list[int], stop_distance: float):
        self.entry_bars = set(entry_bars)
        self.stop_distance = stop_distance

    def entries(self, bars: pd.DataFrame) -> pd.Series:
        mask = [i in self.entry_bars for i in range(len(bars))]
        return pd.Series(mask, index=bars.index)

    def stop_price(self, bars: pd.DataFrame, i: int) -> float:
        # Measure the stop from the bar that fills the order (next open), which is
        # what the tests below assert on.
        fill_bar = min(i + 1, len(bars) - 1)
        return float(bars["open"].iloc[fill_bar]) - self.stop_distance


def bars_from(rows):
    """rows: list of (open, high, low, close)."""
    idx = pd.date_range("2026-01-01", periods=len(rows), freq="D", tz="UTC")
    return pd.DataFrame(
        {
            "open": [r[0] for r in rows],
            "high": [r[1] for r in rows],
            "low": [r[2] for r in rows],
            "close": [r[3] for r in rows],
            "volume": [1000] * len(rows),
        },
        index=idx,
    )


@pytest.fixture
def settings():
    return Settings(mode="paper", equity=100000.0, slippage_bps=0.0, crypto_fee_bps=0.0)


def test_entry_fills_at_next_bar_open(settings):
    # Signal on bar 0. Bar 1 open is 110, so the fill must be 110, not bar 0 close.
    bars = bars_from(
        [
            (100, 101, 99, 100),   # 0 signal
            (110, 112, 109, 111),  # 1 fill at open 110
            (111, 113, 110, 112),  # 2 still open
            (112, 114, 111, 113),  # 3 exit signal-free run
        ]
    )
    strategy = ScriptedStrategy(entry_bars=[0], stop_distance=50)

    result = run_backtest(bars, strategy, settings, "TEST")

    assert len(result.trades) == 1
    assert result.trades[0].entry_price == pytest.approx(110.0)
    assert result.trades[0].entry_ts == bars.index[1]


def test_stop_exit_fills_at_the_stop_price(settings):
    # Entry at 110 with a 10-wide stop -> stop 100. Bar 2 pierces it (low 98).
    bars = bars_from(
        [
            (100, 101, 99, 100),   # 0 signal, stop = 100 - 10
            (110, 111, 109, 110),  # 1 fill at 110, stop 100
            (110, 111, 98, 99),    # 2 low 98 pierces 100 -> exit at 100
            (99, 100, 98, 99),     # 3
        ]
    )
    strategy = ScriptedStrategy(entry_bars=[0], stop_distance=10)

    result = run_backtest(bars, strategy, settings, "TEST")

    assert len(result.trades) == 1
    assert result.trades[0].exit_price == pytest.approx(100.0)
    assert result.trades[0].exit_reason == "stop"


def test_pnl_and_r_multiple_on_a_winning_trade(settings):
    bars = bars_from(
        [
            (100, 101, 99, 100),
            (110, 111, 109, 110),  # fill 110, risk 2 per share
            (120, 125, 119, 124),  # no stop hit
            (124, 126, 123, 125),
        ]
    )
    strategy = ScriptedStrategy(entry_bars=[0], stop_distance=2)

    result = run_backtest(bars, strategy, settings, "TEST", starting_equity=100000.0)

    trade = result.trades[0]
    # Live sizing: 1% of 100000 = 1000 risk over 2 per share = 500 shares.
    # The old "all the cash" sizing would have bought 909 shares.
    assert trade.qty == pytest.approx(500.0)
    assert trade.pnl == pytest.approx(trade.qty * (125 - 110))
    assert trade.r_multiple == pytest.approx((125 - 110) / 2)


def test_risk_sizing_never_exceeds_available_cash(settings):
    bars = bars_from(
        [
            (100, 101, 99, 100),
            (10, 11, 9, 10),  # fill at 10 with a 9-wide stop -> 111 shares by risk
            (12, 13, 11, 12),
        ]
    )
    strategy = ScriptedStrategy(entry_bars=[0], stop_distance=9)

    result = run_backtest(bars, strategy, settings, "TEST", starting_equity=1000.0)

    trade = result.trades[0]
    assert trade.qty * trade.entry_price <= 1000.0


def test_stop_that_gaps_through_fills_at_the_open(settings):
    bars = bars_from(
        [
            (100, 101, 99, 100),   # 0 signal
            (110, 111, 109, 110),  # 1 fill 110, stop 100
            (80, 82, 78, 79),      # 2 gaps far below the stop
        ]
    )
    strategy = ScriptedStrategy(entry_bars=[0], stop_distance=10)

    result = run_backtest(bars, strategy, settings, "TEST")

    # A real stop order fills at ~80 here, not at the friendly 100.
    assert result.trades[0].exit_price == pytest.approx(80.0)


def test_the_entry_bar_itself_can_stop_you_out(settings):
    bars = bars_from(
        [
            (100, 101, 99, 100),   # 0 signal
            (110, 111, 95, 96),    # 1 fill 110 then dives through the 100 stop
            (96, 97, 95, 96),
        ]
    )
    strategy = ScriptedStrategy(entry_bars=[0], stop_distance=10)

    result = run_backtest(bars, strategy, settings, "TEST")

    assert result.trades[0].exit_reason == "stop"
    assert result.trades[0].exit_ts == bars.index[1]
    assert result.trades[0].exit_price == pytest.approx(100.0)


def test_costs_reduce_pnl(settings):
    bars = bars_from(
        [
            (100, 101, 99, 100),
            (110, 111, 109, 110),
            (120, 125, 119, 124),
            (124, 126, 123, 125),
        ]
    )
    strategy = ScriptedStrategy(entry_bars=[0], stop_distance=2)

    free = run_backtest(bars, strategy, settings, "TEST")
    costly_settings = Settings(mode="paper", equity=100000.0, slippage_bps=50.0, crypto_fee_bps=0.0)
    costly = run_backtest(bars, strategy, costly_settings, "TEST")

    assert costly.trades[0].pnl < free.trades[0].pnl


def test_crypto_costs_apply_only_to_crypto_symbols(settings):
    bars = bars_from(
        [
            (100, 101, 99, 100),
            (110, 111, 109, 110),
            (120, 125, 119, 124),
            (124, 126, 123, 125),
        ]
    )
    strategy = ScriptedStrategy(entry_bars=[0], stop_distance=2)
    crypto_settings = Settings(mode="paper", equity=100000.0, slippage_bps=0.0, crypto_fee_bps=100.0)

    stock = run_backtest(bars, strategy, crypto_settings, "TEST")
    crypto = run_backtest(bars, strategy, crypto_settings, "BTC/USD")
    both = run_backtest(bars, strategy, crypto_settings, "TEST")
    both_crypto = run_backtest(bars, strategy, crypto_settings, "BTC/USD")

    assert crypto.trades[0].pnl < stock.trades[0].pnl
    assert stock.trades[0].pnl == pytest.approx(both.trades[0].pnl)
    assert crypto.trades[0].pnl == pytest.approx(both_crypto.trades[0].pnl)


def test_never_two_positions_at_once(settings):
    bars = bars_from(
        [
            (100, 101, 99, 100),
            (110, 111, 109, 110),
            (111, 112, 110, 111),
            (112, 113, 111, 112),
            (113, 114, 112, 113),
        ]
    )
    bars.loc[bars.index[2], "close"] = 200.0  # second "signal" while a trade is open
    strategy = ScriptedStrategy(entry_bars=[0, 2], stop_distance=5)

    result = run_backtest(bars, strategy, settings, "TEST")

    assert len(result.trades) == 1


def test_no_trades_when_nothing_fires(settings):
    bars = bars_from([(100, 101, 99, 100)] * 20)
    strategy = ScriptedStrategy(entry_bars=[], stop_distance=5)

    result = run_backtest(bars, strategy, settings, "TEST")

    assert result.trades == []
    assert result.metrics.trades == 0

def test_exit_signal_closes_at_next_open(settings):
    class WithExit(ScriptedStrategy):
        def exits(self, bars):
            mask = [i == 2 for i in range(len(bars))]
            return pd.Series(mask, index=bars.index)

    bars = bars_from(
        [
            (100, 101, 99, 100),   # 0 signal
            (110, 111, 109, 110),  # 1 fill 110
            (111, 112, 109, 111),  # 2 exit signal
            (120, 121, 119, 120),  # 3 exit at open 120
            (100, 101, 99, 100),   # 4 price collapses
            (90, 91, 89, 90),      # 5 would be the "hold to the end" exit
        ]
    )
    strategy = WithExit(entry_bars=[0], stop_distance=5)

    result = run_backtest(bars, strategy, settings, "TEST")

    assert len(result.trades) == 1
    assert result.trades[0].exit_reason == "signal"
    # Holding to the final close would have exited at 90, not 120.
    assert result.trades[0].exit_price == pytest.approx(120.0)
    assert result.trades[0].exit_ts == bars.index[3]


def test_strategy_without_exit_signal_still_works(settings):
    bars = bars_from([(100, 101, 99, 100), (110, 111, 109, 110), (111, 112, 110, 111)])
    strategy = ScriptedStrategy(entry_bars=[0], stop_distance=5)

    result = run_backtest(bars, strategy, settings, "TEST")

    assert len(result.trades) == 1

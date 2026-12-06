import pandas as pd
import pytest

from trades_ai.backtest.engine import Trade
from trades_ai.backtest.metrics import compute_metrics, is_enabled


def make_trade(pnl, r_multiple):
    ts = pd.Timestamp("2026-01-01", tz="UTC")
    return Trade(
        symbol="TEST",
        entry_ts=ts,
        entry_price=100.0,
        exit_ts=ts,
        exit_price=100.0,
        qty=1.0,
        pnl=pnl,
        r_multiple=r_multiple,
        exit_reason="signal",
    )


def test_win_rate_and_averages():
    trades = [make_trade(200, 2.0), make_trade(200, 2.0), make_trade(-100, -1.0), make_trade(-100, -1.0)]
    curve = pd.Series([100000.0], index=pd.DatetimeIndex(["2026-01-01"], tz="UTC"))

    m = compute_metrics(trades, curve, 100000.0)

    assert m.trades == 4
    assert m.win_rate == pytest.approx(0.5)
    assert m.avg_win == pytest.approx(200.0)
    assert m.avg_loss == pytest.approx(-100.0)


def test_expectancy_matches_the_formula():
    trades = [make_trade(200, 2.0), make_trade(200, 2.0), make_trade(-100, -1.0), make_trade(-100, -1.0)]
    curve = pd.Series([100000.0], index=pd.DatetimeIndex(["2026-01-01"], tz="UTC"))

    m = compute_metrics(trades, curve, 100000.0)

    # 0.5 * 2.0 - 0.5 * 1.0 = 0.5 R per trade
    assert m.expectancy_r == pytest.approx(0.5)
    assert m.expectancy_usd == pytest.approx(50.0)
    assert m.profit_factor == pytest.approx(2.0)


def test_profit_factor_is_infinite_without_losses():
    trades = [make_trade(100, 1.0), make_trade(100, 1.0)]
    curve = pd.Series([100200.0], index=pd.DatetimeIndex(["2026-01-01"], tz="UTC"))

    m = compute_metrics(trades, curve, 100000.0)

    assert m.profit_factor == float("inf")
    assert m.max_drawdown_pct == pytest.approx(0.0)


def test_max_drawdown_from_the_equity_curve():
    curve = pd.Series(
        [100000.0, 110000.0, 88000.0, 105000.0],
        index=pd.date_range("2026-01-01", periods=4, tz="UTC"),
    )
    m = compute_metrics([make_trade(5000, 1.0)], curve, 100000.0)

    # Peak 110000 -> trough 88000 = -20%
    assert m.max_drawdown_pct == pytest.approx(20.0)


def test_total_return_from_the_equity_curve():
    curve = pd.Series(
        [100000.0, 112000.0],
        index=pd.date_range("2026-01-01", periods=2, tz="UTC"),
    )
    m = compute_metrics([make_trade(12000, 1.0)], curve, 100000.0)

    assert m.total_return_pct == pytest.approx(12.0)


def test_empty_trades_are_not_enabled():
    curve = pd.Series([100000.0], index=pd.DatetimeIndex(["2026-01-01"], tz="UTC"))
    m = compute_metrics([], curve, 100000.0)

    assert m.trades == 0
    assert is_enabled(m) is False


def test_is_enabled_requires_positive_expectancy_and_bounded_drawdown():
    curve_ok = pd.Series([100000.0, 105000.0], index=pd.date_range("2026-01-01", periods=2, tz="UTC"))
    good = compute_metrics([make_trade(200, 1.0), make_trade(-100, -0.5)], curve_ok, 100000.0)
    assert is_enabled(good) is True

    losing = compute_metrics([make_trade(-100, -1.0), make_trade(-100, -1.0)], curve_ok, 100000.0)
    assert is_enabled(losing) is False

    edge = compute_metrics([make_trade(10, 0.01)], curve_ok, 100000.0)
    assert is_enabled(edge) is True

def test_drawdown_survives_a_zero_equity_point():
    curve = pd.Series([0.0, 100000.0], index=pd.date_range("2026-01-01", periods=2, tz="UTC"))
    m = compute_metrics([make_trade(100, 1.0)], curve, 0.0)
    assert m.max_drawdown_pct >= 0.0
    assert m.max_drawdown_pct == m.max_drawdown_pct  # not NaN

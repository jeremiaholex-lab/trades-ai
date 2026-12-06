import pytest

from trades_ai.config import Settings
from trades_ai.risk.manager import RiskManager


@pytest.fixture
def settings():
    return Settings(
        mode="paper",
        equity=100000.0,
        risk_per_trade_pct=1.0,
        daily_loss_limit_pct=3.0,
        max_positions=5,
    )


def test_size_stock_whole_shares(settings):
    # 1% of 100k = 1000 risk; 10 per share risk -> 100 whole shares.
    d = RiskManager(settings).size("AAPL", 100.0, 90.0, 100000, 0, 0.0, set())
    assert d.allowed is True
    assert d.qty == 100


def test_stock_size_floors_to_whole_shares(settings):
    # 1000 / 30 = 33.33 -> 33 shares, never a fractional stock order.
    d = RiskManager(settings).size("AAPL", 100.0, 70.0, 100000, 0, 0.0, set())
    assert d.qty == 33


def test_size_crypto_fractional(settings):
    d = RiskManager(settings).size("BTC/USD", 50000.0, 49000.0, 100000, 0, 0.0, set())
    assert d.allowed is True
    assert d.qty == 1.0
    assert d.qty == pytest.approx(1.0)


def test_crypto_size_rounds_to_six_decimals(settings):
    d = RiskManager(settings).size("ETH/USD", 3000.0, 2950.0, 100000, 0, 0.0, set())
    assert d.allowed is True
    assert d.qty == round(d.qty, 6)


def test_rejects_stop_at_or_above_price(settings):
    d = RiskManager(settings).size("AAPL", 100.0, 100.0, 100000, 0, 0.0, set())
    assert d.allowed is False
    assert "stop" in d.reason.lower()


def test_rejects_non_positive_stop(settings):
    d = RiskManager(settings).size("AAPL", 100.0, 0.0, 100000, 0, 0.0, set())
    assert d.allowed is False


def test_rejects_size_that_rounds_to_zero(settings):
    # 1000 risk but 5000 per-share risk -> 0.2 shares -> 0 for a stock.
    d = RiskManager(settings).size("AAPL", 5100.0, 100.0, 100000, 0, 0.0, set())
    assert d.allowed is False
    assert "zero" in d.reason.lower() or "small" in d.reason.lower()


def test_rejects_when_max_positions_reached(settings):
    d = RiskManager(settings).size("AAPL", 100.0, 90.0, 100000, 5, 0.0, set())
    assert d.allowed is False
    assert "position" in d.reason.lower()


def test_rejects_symbol_already_held(settings):
    d = RiskManager(settings).size("AAPL", 100.0, 90.0, 100000, 1, 0.0, {"AAPL"})
    assert d.allowed is False
    assert "already" in d.reason.lower()


def test_rejects_when_daily_loss_limit_hit(settings):
    d = RiskManager(settings).size("AAPL", 100.0, 90.0, 100000, 0, -3000.0, set())
    assert d.allowed is False
    assert "daily" in d.reason.lower()


def test_allows_when_daily_loss_under_the_limit(settings):
    d = RiskManager(settings).size("AAPL", 100.0, 90.0, 100000, 0, -2999.0, set())
    assert d.allowed is True


def test_daily_halt_boundary(settings):
    rm = RiskManager(settings)
    assert rm.daily_halt(-2999.0, 100000) is False
    assert rm.daily_halt(-3000.0, 100000) is True
    assert rm.daily_halt(-5000.0, 100000) is True
    assert rm.daily_halt(500.0, 100000) is False


def test_decision_carries_the_stop(settings):
    d = RiskManager(settings).size("AAPL", 100.0, 90.0, 100000, 0, 0.0, set())
    assert d.stop_price == 90.0


def test_risk_scales_with_configured_percentage(settings):
    settings.risk_per_trade_pct = 2.0
    d = RiskManager(settings).size("AAPL", 100.0, 90.0, 100000, 0, 0.0, set())
    assert d.qty == 200

# --- review fixes -----------------------------------------------------------


@pytest.mark.parametrize(
    "price,stop",
    [
        (float("nan"), 90.0),
        (100.0, float("nan")),
        (float("inf"), 90.0),
        (100.0, float("-inf")),
    ],
)
def test_rejects_non_finite_numbers(settings, price, stop):
    d = RiskManager(settings).size("AAPL", price, stop, 100000, 0, 0.0, set())
    assert d.allowed is False
    assert "finite" in d.reason.lower() or "invalid" in d.reason.lower()


def test_daily_halt_fails_closed_on_nan():
    settings = Settings(mode="paper", equity=100000.0, daily_loss_limit_pct=3.0)
    rm = RiskManager(settings)
    assert rm.daily_halt(float("nan"), 100000) is True
    assert rm.daily_halt(0.0, float("nan")) is True


def test_notional_is_capped_by_available_cash(settings):
    # A 1% stop sizes to 100% of equity; with only 50000 of cash, cap it there.
    d = RiskManager(settings).size("AAPL", 100.0, 99.0, 100000, 0, 0.0, set(), cash=50000)
    assert d.allowed is True
    assert d.qty * 100.0 <= 50000.0


def test_zero_cash_is_a_rejection(settings):
    d = RiskManager(settings).size("AAPL", 100.0, 90.0, 100000, 0, 0.0, set(), cash=0.0)
    assert d.allowed is False

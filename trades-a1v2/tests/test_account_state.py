"""Account state: read-only broker facts, capacity, daily-loss reporting."""

from types import SimpleNamespace

from trades_ai.tools.account_state import build_account_state


class _FakeBroker:
    def account_equity(self):
        return 100000.0

    def positions(self):
        return [
            SimpleNamespace(symbol="SPY", qty=10, avg_entry_price=500.0, market_value=5100.0),
            SimpleNamespace(symbol="BTC/USD", qty=0.5, avg_entry_price=90000.0, market_value=46000.0),
        ]


def test_positions_and_capacity():
    state = build_account_state(_FakeBroker(), max_positions=5)
    assert state.equity == 100000.0
    assert state.position_count == 2
    assert state.positions[0].symbol == "SPY"
    assert state.positions[1].qty == 0.5
    assert state.has_capacity is True


def test_capacity_full_and_unknown():
    full = build_account_state(_FakeBroker(), max_positions=2)
    assert full.has_capacity is False
    unknown = build_account_state(_FakeBroker())
    assert unknown.has_capacity is None
    assert unknown.max_positions is None


def test_daily_loss_pct_used():
    losing = build_account_state(_FakeBroker(), realized_pnl_today=-1500.0, start_equity_today=100000.0)
    assert losing.daily_loss_pct_used == 1.5
    winning = build_account_state(_FakeBroker(), realized_pnl_today=500.0, start_equity_today=100000.0)
    assert winning.daily_loss_pct_used == 0.0
    unknown = build_account_state(_FakeBroker(), realized_pnl_today=-1500.0)
    assert unknown.daily_loss_pct_used is None

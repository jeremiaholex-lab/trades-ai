from datetime import datetime, timezone

import pandas as pd
import pytest

from trades_ai.advisor.llm import Advice
from trades_ai.broker.alpaca import Position
from trades_ai.config import Settings
from trades_ai.journal.trade_log import Journal
from trades_ai.risk.manager import RiskDecision
from trades_ai.runner.scheduler import Runner


def breakout_bars(n=40, last_close=None):
    highs = [101.0] * (n - 1) + [110.0]
    closes = [100.0] * (n - 1) + [109.0]
    if last_close is not None:
        closes[-1] = last_close
        highs[-1] = last_close + 1
    idx = pd.date_range("2026-01-01", periods=n, freq="D", tz="UTC")
    return pd.DataFrame(
        {
            "open": closes,
            "high": highs,
            "low": [c - 1 for c in closes],
            "close": closes,
            "volume": [1000] * n,
        },
        index=idx,
    )


def flat_bars(n=40):
    idx = pd.date_range("2026-01-01", periods=n, freq="D", tz="UTC")
    return pd.DataFrame(
        {
            "open": [100.0] * n,
            "high": [100.5] * n,
            "low": [99.5] * n,
            "close": [100.0] * n,
            "volume": [1000] * n,
        },
        index=idx,
    )


class FakeMarket:
    def __init__(self, bars_by_symbol):
        self.bars_by_symbol = bars_by_symbol

    def bars(self, symbol, timeframe="1Day", lookback_days=365):
        return self.bars_by_symbol.get(symbol, flat_bars())


class FakeBroker:
    def __init__(self, equity=100000.0, day_pnl=0.0, market_open=True, positions=None):
        self._equity = equity
        self._day_pnl = day_pnl
        self._market_open = market_open
        self._positions = positions or []
        self.submitted = []
        self.exits = []

    def account_equity(self):
        return self._equity

    def day_pnl(self):
        return self._day_pnl

    def positions(self):
        return self._positions

    def is_market_open(self):
        return self._market_open

    def submit_entry(self, symbol, qty, stop_price, client_order_id):
        self.submitted.append((symbol, qty, stop_price, client_order_id))
        return "order-1"

    def submit_exit(self, symbol, qty, client_order_id):
        self.exits.append((symbol, qty, client_order_id))
        return "order-2"


class AlwaysAllowAdvisor:
    def review(self, symbol, headlines, signal_reason):
        return Advice(allow=True, reason="clean", tags=[])

    def summarize(self, events):
        return "summary"


class AlwaysVetoAdvisor:
    def review(self, symbol, headlines, signal_reason):
        return Advice(allow=False, reason="trading halted", tags=["rule_veto"])

    def summarize(self, events):
        return "summary"


@pytest.fixture
def settings():
    return Settings(
        mode="paper",
        equity=100000.0,
        risk_per_trade_pct=1.0,
        daily_loss_limit_pct=3.0,
        max_positions=5,
        universe_stocks=["AAPL"],
        universe_crypto=["BTC/USD"],
        strategies={
            "breakout": {"enabled": True, "lookback": 20, "atr_stop_mult": 2.0},
            "pullback": {"enabled": False},
            "crypto_momentum": {"enabled": True, "lookback": 20, "atr_stop_mult": 2.0},
        },
        advisor_enabled=False,
    )


def make_runner(settings, broker, market, journal, advisor=None):
    from trades_ai.risk.manager import RiskManager

    return Runner(
        settings=settings,
        market=market,
        broker=broker,
        risk=RiskManager(settings),
        advisor=advisor or AlwaysAllowAdvisor(),
        journal=journal,
    )


def test_market_closed_skips_stocks(settings, tmp_path):
    broker = FakeBroker(market_open=False)
    market = FakeMarket({"AAPL": breakout_bars(), "BTC/USD": breakout_bars()})
    journal = Journal(tmp_path / "j.sqlite")
    runner = make_runner(settings, broker, market, journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))

    submitted_symbols = [s for s, *_ in broker.submitted]
    assert "AAPL" not in submitted_symbols


def test_crypto_trades_outside_stock_hours(settings, tmp_path):
    broker = FakeBroker(market_open=False)
    market = FakeMarket({"BTC/USD": breakout_bars()})
    journal = Journal(tmp_path / "j.sqlite")
    runner = make_runner(settings, broker, market, journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))

    submitted_symbols = [s for s, *_ in broker.submitted]
    assert "BTC/USD" in submitted_symbols


def test_daily_halt_blocks_all_entries(settings, tmp_path):
    broker = FakeBroker(day_pnl=-3500.0, market_open=True)
    market = FakeMarket({"AAPL": breakout_bars(), "BTC/USD": breakout_bars()})
    journal = Journal(tmp_path / "j.sqlite")
    runner = make_runner(settings, broker, market, journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))

    assert broker.submitted == []
    assert any(e.kind == "risk_reject" for e in journal.events())


def test_dry_run_never_touches_the_broker(settings, tmp_path):
    class ExplodingBroker(FakeBroker):
        def submit_entry(self, *args, **kwargs):
            raise AssertionError("dry run must not submit orders")

        def submit_exit(self, *args, **kwargs):
            raise AssertionError("dry run must not submit orders")

    broker = ExplodingBroker(market_open=True)
    market = FakeMarket({"AAPL": breakout_bars(), "BTC/USD": breakout_bars()})
    journal = Journal(tmp_path / "j.sqlite")
    runner = make_runner(settings, broker, market, journal)

    actions = runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc), dry_run=True)

    assert actions
    assert any(e.kind == "order_submitted" for e in journal.events())


def test_advisor_veto_blocks_the_order(settings, tmp_path):
    broker = FakeBroker(market_open=True)
    market = FakeMarket({"AAPL": breakout_bars()})
    journal = Journal(tmp_path / "j.sqlite")
    runner = make_runner(settings, broker, market, journal, advisor=AlwaysVetoAdvisor())

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))

    assert broker.submitted == []
    vetoes = journal.events(kind="veto")
    assert vetoes and vetoes[0].symbol == "AAPL"


def test_crypto_stop_exits_a_losing_position(settings, tmp_path):
    broker = FakeBroker(
        market_open=False,
        positions=[Position(symbol="BTC/USD", qty=0.5, avg_entry_price=50000.0, market_value=24000.0)],
    )
    market = FakeMarket({"BTC/USD": flat_bars()})
    journal = Journal(tmp_path / "j.sqlite")
    journal.record(
        "order_submitted",
        "BTC/USD",
        {"client_order_id": "coid-btc", "stop_price": 101.0},
        "entry",
    )
    runner = make_runner(settings, broker, market, journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))

    assert broker.exits
    assert broker.exits[0][0] == "BTC/USD"


def test_open_crypto_position_does_not_re_enter(settings, tmp_path):
    broker = FakeBroker(
        market_open=False,
        positions=[Position(symbol="BTC/USD", qty=0.5, avg_entry_price=50000.0, market_value=24000.0)],
    )
    market = FakeMarket({"BTC/USD": breakout_bars()})
    journal = Journal(tmp_path / "j.sqlite")
    journal.record("order_submitted", "BTC/USD", {"client_order_id": "c", "stop_price": 90.0}, "")
    runner = make_runner(settings, broker, market, journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))

    assert broker.submitted == []


def test_signal_is_journaled_with_a_reason(settings, tmp_path):
    broker = FakeBroker(market_open=True)
    market = FakeMarket({"AAPL": breakout_bars()})
    journal = Journal(tmp_path / "j.sqlite")
    runner = make_runner(settings, broker, market, journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))

    signals = journal.events(kind="signal")
    assert signals and signals[0].reason


def test_cycle_errors_are_journaled_and_do_not_crash(settings, tmp_path):
    class BrokenMarket(FakeMarket):
        def bars(self, *args, **kwargs):
            raise RuntimeError("data vendor down")

    broker = FakeBroker(market_open=True)
    journal = Journal(tmp_path / "j.sqlite")
    runner = make_runner(settings, broker, BrokenMarket({}), journal)

    actions = runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))

    errors = journal.events(kind="error")
    assert errors
    assert actions

def test_exit_signal_closes_a_held_stock_position(settings, tmp_path):
    # A held AAPL position whose bars now close below the fast average.
    falling = breakout_bars()
    falling.loc[falling.index[-1], "close"] = 50.0
    falling.loc[falling.index[-1], "low"] = 49.0
    falling.loc[falling.index[-1], "high"] = 51.0

    broker = FakeBroker(
        market_open=True,
        positions=[Position(symbol="AAPL", qty=10, avg_entry_price=100.0, market_value=500.0)],
    )
    journal = Journal(tmp_path / "j.sqlite")
    journal.record("order_submitted", "AAPL", {"client_order_id": "c1", "stop_price": 40.0}, "")
    runner = make_runner(settings, broker, FakeMarket({"AAPL": falling}), journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))

    assert broker.exits and broker.exits[0][0] == "AAPL"


def test_held_position_above_its_exit_rule_is_kept(settings, tmp_path):
    broker = FakeBroker(
        market_open=True,
        positions=[Position(symbol="AAPL", qty=10, avg_entry_price=100.0, market_value=1090.0)],
    )
    journal = Journal(tmp_path / "j.sqlite")
    journal.record("order_submitted", "AAPL", {"client_order_id": "c1", "stop_price": 90.0}, "")
    runner = make_runner(settings, broker, FakeMarket({"AAPL": breakout_bars()}), journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))

    assert broker.exits == []

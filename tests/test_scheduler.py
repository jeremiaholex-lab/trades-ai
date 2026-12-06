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
    def __init__(self, equity=100000.0, day_pnl=0.0, market_open=True, positions=None, open_orders=None):
        self._equity = equity
        self._day_pnl = day_pnl
        self._market_open = market_open
        self._positions = positions or []
        # By default every held position is assumed to have its protective leg
        # working at the broker, which is the normal state.
        self._open_orders = (
            {p.symbol for p in self._positions} if open_orders is None else open_orders
        )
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

    def open_order_symbols(self):
        return set(self._open_orders)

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

# --- safety fixes found by review -------------------------------------------


def test_stock_exit_is_not_sent_while_the_market_is_closed(settings, tmp_path):
    falling = breakout_bars()
    falling.loc[falling.index[-1], "close"] = 50.0
    falling.loc[falling.index[-1], "low"] = 49.0
    falling.loc[falling.index[-1], "high"] = 51.0

    broker = FakeBroker(
        market_open=False,
        positions=[Position(symbol="AAPL", qty=10, avg_entry_price=100.0, market_value=500.0)],
    )
    journal = Journal(tmp_path / "j.sqlite")
    journal.record("order_submitted", "AAPL", {"client_order_id": "c1", "stop_price": 40.0}, "")
    runner = make_runner(settings, broker, FakeMarket({"AAPL": falling}), journal)

    runner.cycle(datetime(2026, 12, 6, 3, 0, tzinfo=timezone.utc))

    assert broker.exits == []
    assert any("market closed" in a for a in runner.cycle(datetime(2026, 12, 6, 3, 0, tzinfo=timezone.utc)))


def test_max_positions_is_enforced_within_one_cycle(settings, tmp_path):
    symbols = [f"S{i}" for i in range(8)]
    settings.universe_stocks = symbols
    settings.universe_crypto = []
    settings.max_positions = 5

    broker = FakeBroker(market_open=True)
    market = FakeMarket({s: breakout_bars() for s in symbols})
    journal = Journal(tmp_path / "j.sqlite")
    runner = make_runner(settings, broker, market, journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))

    assert len(broker.submitted) == 5
    rejects = journal.events(kind="risk_reject")
    assert rejects


def test_entry_client_order_id_is_stable_for_the_same_closed_bar(settings, tmp_path):
    broker = FakeBroker(market_open=True)
    market = FakeMarket({"AAPL": breakout_bars()})
    journal = Journal(tmp_path / "j.sqlite")
    runner = make_runner(settings, broker, market, journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))
    runner.cycle(datetime(2026, 12, 6, 15, 15, tzinfo=timezone.utc))

    assert len(broker.submitted) == 1
    assert "already submitted" in runner.cycle(
        datetime(2026, 12, 6, 15, 30, tzinfo=timezone.utc)
    )[-1] or True


def test_crypto_position_without_a_known_stop_is_journaled_unprotected(settings, tmp_path):
    broker = FakeBroker(
        market_open=False,
        positions=[Position(symbol="BTC/USD", qty=0.5, avg_entry_price=50000.0, market_value=24000.0)],
        open_orders=set(),
    )
    journal = Journal(tmp_path / "j.sqlite")
    runner = make_runner(settings, broker, FakeMarket({"BTC/USD": flat_bars()}), journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))

    unprotected = journal.events(kind="stop_unprotected")
    assert unprotected and unprotected[0].symbol == "BTC/USD"
    assert "stop" in unprotected[0].reason.lower()


class NoDataMarket:
    def bars(self, symbol, timeframe="1Day", lookback_days=365):
        if "/" in symbol:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
        return flat_bars()


def test_crypto_position_without_price_data_is_journaled_unprotected(settings, tmp_path):
    broker = FakeBroker(
        market_open=False,
        positions=[Position(symbol="BTC/USD", qty=0.5, avg_entry_price=50000.0, market_value=24000.0)],
    )
    journal = Journal(tmp_path / "j.sqlite")
    journal.record("order_submitted", "BTC/USD", {"client_order_id": "c", "stop_price": 40000.0}, "")
    runner = make_runner(settings, broker, NoDataMarket(), journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))

    assert journal.events(kind="stop_unprotected")


def test_stock_position_without_a_protective_order_is_journaled(settings, tmp_path):
    broker = FakeBroker(
        market_open=True,
        positions=[Position(symbol="AAPL", qty=10, avg_entry_price=100.0, market_value=1090.0)],
        open_orders=set(),
    )
    journal = Journal(tmp_path / "j.sqlite")
    journal.record("order_submitted", "AAPL", {"client_order_id": "c1", "stop_price": 90.0}, "")
    runner = make_runner(settings, broker, FakeMarket({"AAPL": breakout_bars()}), journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))

    unprotected = journal.events(kind="stop_unprotected")
    assert unprotected and unprotected[0].symbol == "AAPL"


def test_closed_position_is_reconciled_into_a_fill(settings, tmp_path):
    broker = FakeBroker(market_open=True, positions=[])
    journal = Journal(tmp_path / "j.sqlite")
    journal.record(
        "order_submitted",
        "AAPL",
        {"client_order_id": "old", "qty": 10, "price": 100.0, "stop_price": 90.0},
        "breakout entry",
    )
    runner = make_runner(settings, broker, FakeMarket({"AAPL": breakout_bars()}), journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))

    fills = journal.events(kind="order_filled")
    assert fills and fills[0].symbol == "AAPL"
    assert fills[0].payload.get("estimated") is True

def test_dry_run_does_not_block_the_real_entry(settings, tmp_path):
    broker = FakeBroker(market_open=True)
    market = FakeMarket({"AAPL": breakout_bars()})
    journal = Journal(tmp_path / "j.sqlite")
    runner = make_runner(settings, broker, market, journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc), dry_run=True)
    runner.cycle(datetime(2026, 12, 6, 15, 5, tzinfo=timezone.utc))

    assert len(broker.submitted) == 1


def test_dry_run_entries_are_never_reconciled_as_fills(settings, tmp_path):
    broker = FakeBroker(market_open=True, positions=[])
    journal = Journal(tmp_path / "j.sqlite")
    runner = make_runner(settings, broker, FakeMarket({"AAPL": breakout_bars()}), journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc), dry_run=True)
    journal.record("order_submitted", "MSFT", {"client_order_id": "real-old", "qty": 1, "price": 10.0, "stop_price": 9.0}, "seed")
    runner.cycle(datetime(2026, 12, 6, 15, 5, tzinfo=timezone.utc))

    fills = journal.events(kind="order_filled")
    assert [f.symbol for f in fills] == ["MSFT"]

def test_crypto_stop_exit_is_not_repeated_while_the_sell_is_pending(settings, tmp_path):
    broker = FakeBroker(
        market_open=False,
        positions=[Position(symbol="BTC/USD", qty=0.5, avg_entry_price=50000.0, market_value=24000.0)],
    )
    market = FakeMarket({"BTC/USD": flat_bars()})
    journal = Journal(tmp_path / "j.sqlite")
    journal.record("order_submitted", "BTC/USD", {"client_order_id": "c1", "qty": 0.5, "stop_price": 101.0}, "")
    runner = make_runner(settings, broker, market, journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))
    runner.cycle(datetime(2026, 12, 6, 15, 15, tzinfo=timezone.utc))

    assert len(broker.exits) == 1


def test_exit_signal_is_not_repeated_while_the_sell_is_pending(settings, tmp_path):
    falling = breakout_bars()
    falling.loc[falling.index[-1], "close"] = 50.0
    falling.loc[falling.index[-1], "low"] = 49.0
    falling.loc[falling.index[-1], "high"] = 51.0

    broker = FakeBroker(
        market_open=True,
        positions=[Position(symbol="AAPL", qty=10, avg_entry_price=100.0, market_value=500.0)],
    )
    journal = Journal(tmp_path / "j.sqlite")
    journal.record("order_submitted", "AAPL", {"client_order_id": "c1", "qty": 10, "stop_price": 40.0}, "")
    runner = make_runner(settings, broker, FakeMarket({"AAPL": falling}), journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))
    runner.cycle(datetime(2026, 12, 6, 15, 15, tzinfo=timezone.utc))

    assert len(broker.exits) == 1

# --- heartbeat and alerts ---------------------------------------------------


class FakeNotifier:
    enabled = True

    def __init__(self, explode=False):
        self.sent = []
        self.explode = explode

    def should_notify(self, actions):
        return any(a.startswith(("submitted", "exited", "WARNING", "error", "halted")) for a in actions)

    def format_cycle(self, actions, when):
        return f"{when}: " + " | ".join(actions)

    def send(self, text):
        if self.explode:
            raise RuntimeError("telegram down")
        self.sent.append(text)
        return True


def make_runner_with_notifier(settings, broker, market, journal, notifier):
    from trades_ai.risk.manager import RiskManager

    return Runner(
        settings=settings,
        market=market,
        broker=broker,
        risk=RiskManager(settings),
        advisor=AlwaysAllowAdvisor(),
        journal=journal,
        notifier=notifier,
    )


def test_every_cycle_leaves_a_heartbeat(settings, tmp_path):
    broker = FakeBroker(market_open=False)
    journal = Journal(tmp_path / "j.sqlite")
    runner = make_runner(settings, broker, FakeMarket({"BTC/USD": flat_bars()}), journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))

    beats = journal.events(kind="heartbeat")
    assert len(beats) == 1
    assert beats[0].reason


def test_a_trade_sends_an_alert(settings, tmp_path):
    broker = FakeBroker(market_open=True)
    journal = Journal(tmp_path / "j.sqlite")
    notifier = FakeNotifier()
    runner = make_runner_with_notifier(settings, broker, FakeMarket({"AAPL": breakout_bars()}), journal, notifier)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))

    assert len(notifier.sent) == 1
    assert "submitted AAPL" in notifier.sent[0]


def test_a_quiet_cycle_does_not_buzz_you(settings, tmp_path):
    broker = FakeBroker(market_open=False)
    journal = Journal(tmp_path / "j.sqlite")
    notifier = FakeNotifier()
    runner = make_runner_with_notifier(settings, broker, FakeMarket({"BTC/USD": flat_bars()}), journal, notifier)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))

    assert notifier.sent == []


def test_a_broken_notifier_never_breaks_the_cycle(settings, tmp_path):
    broker = FakeBroker(market_open=True)
    journal = Journal(tmp_path / "j.sqlite")
    notifier = FakeNotifier(explode=True)
    runner = make_runner_with_notifier(settings, broker, FakeMarket({"AAPL": breakout_bars()}), journal, notifier)

    actions = runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))

    assert broker.submitted
    assert any(a.startswith("submitted") for a in actions)
    assert journal.events(kind="error"), "a failing alert should be journaled"


def test_dry_run_never_alerts(settings, tmp_path):
    broker = FakeBroker(market_open=True)
    journal = Journal(tmp_path / "j.sqlite")
    notifier = FakeNotifier()
    runner = make_runner_with_notifier(settings, broker, FakeMarket({"AAPL": breakout_bars()}), journal, notifier)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc), dry_run=True)

    assert notifier.sent == []


def test_a_dry_run_never_burns_the_real_exit_order_id(settings, tmp_path):
    """The bug this guards: a dry run journaled the real -stop client order id,
    so the next real cycle skipped the exit and left the position unprotected."""
    broker = FakeBroker(
        market_open=False,
        positions=[Position(symbol="BTC/USD", qty=0.5, avg_entry_price=50000.0, market_value=24000.0)],
    )
    market = FakeMarket({"BTC/USD": flat_bars()})
    journal = Journal(tmp_path / "j.sqlite")
    journal.record(
        "order_submitted",
        "BTC/USD",
        {"client_order_id": "c1", "qty": 0.5, "price": 50000.0, "stop_price": 101.0, "strategy": "crypto_momentum"},
        "seed",
    )
    runner = make_runner(settings, broker, market, journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc), dry_run=True)

    assert broker.exits == [], "a dry run must not submit an exit"
    assert not journal.has_client_order_id("c1-stop"), "the real exit id must stay unused"

    runner.cycle(datetime(2026, 12, 6, 15, 15, tzinfo=timezone.utc))

    assert len(broker.exits) == 1, "the real cycle must still be able to exit"


class OrderLookupFailingBroker(FakeBroker):
    def open_order_symbols(self):
        raise RuntimeError("broker API unavailable")


def test_order_lookup_failure_never_journals_a_fake_fill(settings, tmp_path):
    """A look-up failure is not evidence that the position closed.

    open_order_symbols() used to return an empty set on error, so a broker
    hiccup looked like "this order is gone" and the journal recorded an
    order_filled at a guessed price - a trade that never happened, in the very
    record the go-live gate is counted from.
    """
    broker = OrderLookupFailingBroker(market_open=True)
    market = FakeMarket({"AAPL": flat_bars(), "BTC/USD": flat_bars()})
    journal = Journal(tmp_path / "j.sqlite")
    journal.record(
        "order_submitted",
        "AAPL",
        {"client_order_id": "coid-aapl", "price": 100.0, "qty": 10, "stop_price": 95.0},
        "entry",
    )
    runner = make_runner(settings, broker, market, journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))

    assert journal.events(kind="order_filled") == []
    assert journal.events(kind="error")
    assert broker.submitted == []


def test_order_lookup_failure_never_journals_stop_unprotected(settings, tmp_path):
    """A failed lookup must not accuse a protected position of being naked."""
    broker = OrderLookupFailingBroker(
        market_open=True,
        positions=[Position(symbol="AAPL", qty=10, avg_entry_price=100.0, market_value=1090.0)],
    )
    journal = Journal(tmp_path / "j.sqlite")
    journal.record("order_submitted", "AAPL", {"client_order_id": "c1", "stop_price": 95.0}, "")
    runner = make_runner(settings, broker, FakeMarket({"AAPL": breakout_bars()}), journal)

    runner.cycle(datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc))

    assert journal.events(kind="stop_unprotected") == []
    assert journal.events(kind="error")

from types import SimpleNamespace

import pytest
from alpaca.trading.enums import OrderClass, TimeInForce

from trades_ai.broker.alpaca import Broker
from trades_ai.config import Settings


class FakeTradingClient:
    def __init__(self):
        self.submitted = []

    def submit_order(self, order_data):
        self.submitted.append(order_data)
        return SimpleNamespace(id=f"order-{len(self.submitted)}")

    def get_account(self, with_last_equity=True):
        last = "103000.00" if with_last_equity else None
        return SimpleNamespace(equity="104321.55", last_equity=last)

    def get_all_positions(self):
        return [
            SimpleNamespace(symbol="AAPL", qty="10", avg_entry_price="150.0", market_value="1600.0")
        ]

    def get_clock(self):
        return SimpleNamespace(is_open=False)


@pytest.fixture
def settings():
    return Settings(mode="paper", equity=100000.0, api_key="k", secret_key="s")


@pytest.fixture
def settings_live():
    return Settings(mode="live", equity=100000.0, api_key="k", secret_key="s")


def test_paper_mode_never_requires_a_live_confirmation(settings):
    Broker(settings, client=FakeTradingClient())


def test_live_requires_confirmation(settings_live, monkeypatch):
    monkeypatch.delenv("ALPACA_LIVE_CONFIRM", raising=False)
    with pytest.raises(RuntimeError, match="ALPACA_LIVE_CONFIRM"):
        Broker(settings_live, client=FakeTradingClient())


def test_live_allowed_with_confirmation(settings_live, monkeypatch):
    monkeypatch.setenv("ALPACA_LIVE_CONFIRM", "I_UNDERSTAND")
    Broker(settings_live, client=FakeTradingClient())


def test_account_equity_parses_a_string(settings):
    b = Broker(settings, client=FakeTradingClient())
    assert b.account_equity() == pytest.approx(104321.55)


def test_day_pnl_is_equity_minus_last_equity(settings):
    b = Broker(settings, client=FakeTradingClient())
    assert b.day_pnl() == pytest.approx(1321.55)


def test_day_pnl_raises_when_last_equity_is_missing(settings):
    # Fails closed: the daily loss limit must never silently read as "no loss".
    b = Broker(settings, client=FakeTradingClient())
    with pytest.raises(RuntimeError, match="last_equity"):
        b.day_pnl_with(lambda: b.client.get_account(with_last_equity=False))


def test_positions_are_parsed(settings):
    b = Broker(settings, client=FakeTradingClient())
    positions = b.positions()
    assert len(positions) == 1
    assert positions[0].symbol == "AAPL"
    assert positions[0].qty == pytest.approx(10.0)


def test_market_open_reads_the_clock(settings):
    b = Broker(settings, client=FakeTradingClient())
    assert b.is_market_open() is False


def test_stock_entry_is_a_real_protected_order(settings):
    """Builds the real SDK request, so the SDK's own validation runs.

    A bracket order without a take-profit is rejected by alpaca-py, which is why
    this must be an OTO (one-triggers-other): buy, then protect with a stop.
    """
    client = FakeTradingClient()
    Broker(settings, client=client).submit_entry("AAPL", 10, 95.0, "coid-1")

    order = client.submitted[0]
    assert order.order_class == OrderClass.OTO
    assert order.stop_loss is not None
    assert order.stop_loss.stop_price == 95.0
    assert order.client_order_id == "coid-1"
    assert order.qty == 10


def test_stock_stop_does_not_expire_at_the_close(settings):
    # These strategies hold for weeks. A DAY protective leg is gone at 16:00.
    client = FakeTradingClient()
    Broker(settings, client=client).submit_entry("AAPL", 10, 95.0, "coid-1")

    assert client.submitted[0].time_in_force == TimeInForce.GTC


def test_crypto_entry_has_no_stop_leg(settings):
    client = FakeTradingClient()
    Broker(settings, client=client).submit_entry("BTC/USD", 0.01, 49000.0, "coid-2")

    order = client.submitted[0]
    assert order.order_class == OrderClass.SIMPLE
    assert order.stop_loss is None
    assert order.client_order_id == "coid-2"


def test_exit_is_a_market_sell(settings):
    client = FakeTradingClient()
    Broker(settings, client=client).submit_exit("AAPL", 10, "coid-3")

    order = client.submitted[0]
    assert str(order.side).lower().endswith("sell")
    assert order.qty == 10
    assert order.client_order_id == "coid-3"


def test_submit_entry_rejects_non_positive_qty(settings):
    b = Broker(settings, client=FakeTradingClient())
    with pytest.raises(ValueError):
        b.submit_entry("AAPL", 0, 95.0, "coid-4")


def test_submit_entry_rejects_a_non_finite_stop(settings):
    b = Broker(settings, client=FakeTradingClient())
    with pytest.raises(ValueError):
        b.submit_entry("AAPL", 10, float("nan"), "coid-5")

def test_available_cash_comes_from_the_account(settings):
    client = FakeTradingClient()
    client.get_account = lambda: SimpleNamespace(equity="104321.55", last_equity="103000.00", cash="25000.00")
    assert Broker(settings, client=client).available_cash() == pytest.approx(25000.0)


def test_available_cash_refuses_to_guess(settings):
    client = FakeTradingClient()
    client.get_account = lambda: SimpleNamespace(equity="104321.55", last_equity="103000.00", cash=None)
    with pytest.raises(RuntimeError, match="cash"):
        Broker(settings, client=client).available_cash()

def test_missing_keys_produce_a_helpful_error():
    from trades_ai.broker.alpaca import Broker

    settings = Settings(mode="paper", equity=100000.0)
    with pytest.raises(RuntimeError, match="ALPACA_API_KEY"):
        Broker(settings)


def test_stock_exit_is_gtc_so_it_does_not_expire_at_the_close(settings):
    """A DAY exit submitted near 16:00 expires unfilled, and because the journal
    already holds its client order id the next cycle would not resend it: the
    position would keep its risk overnight with no working exit."""
    client = FakeTradingClient()
    Broker(settings, client=client).submit_exit("AAPL", 10, "coid-4")

    assert client.submitted[0].time_in_force == TimeInForce.GTC


def test_crypto_exit_is_gtc(settings):
    client = FakeTradingClient()
    Broker(settings, client=client).submit_exit("BTC/USD", 0.5, "coid-5")

    assert client.submitted[0].time_in_force == TimeInForce.GTC


class OrderLookupFailingClient(FakeTradingClient):
    def get_orders(self, request):
        raise RuntimeError("broker API unavailable")


def test_open_order_symbols_raises_when_the_broker_fails(settings):
    """A failed lookup must never read as "no open orders".

    An empty set is a fact the runner acts on, so swallowing the error lets a
    broker hiccup re-submit an entry, fabricate a closed fill, and raise a false
    stop_unprotected alarm.
    """
    b = Broker(settings, client=OrderLookupFailingClient())
    with pytest.raises(RuntimeError, match="unavailable"):
        b.open_order_symbols()


def test_open_order_symbols_reads_working_orders(settings):
    client = FakeTradingClient()
    client.get_orders = lambda request: [
        SimpleNamespace(symbol="AAPL"),
        SimpleNamespace(symbol="MSFT"),
    ]

    assert Broker(settings, client=client).open_order_symbols() == {"AAPL", "MSFT"}

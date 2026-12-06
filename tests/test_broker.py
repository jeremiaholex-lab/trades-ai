from types import SimpleNamespace

import pytest

from trades_ai.broker.alpaca import Broker
from trades_ai.config import Settings


class FakeTradingClient:
    def __init__(self):
        self.submitted = []

    def submit_order(self, order_data):
        self.submitted.append(order_data)
        return SimpleNamespace(id=f"order-{len(self.submitted)}")

    def get_account(self):
        return SimpleNamespace(equity="104321.55", last_equity="103000.00")

    def get_all_positions(self):
        return [
            SimpleNamespace(symbol="AAPL", qty="10", avg_entry_price="150.0", market_value="1600.0")
        ]

    def get_clock(self):
        return SimpleNamespace(is_open=False)


class FakeOrderData:
    """Records the fields the broker sets, so tests can assert on them."""

    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


@pytest.fixture
def settings():
    return Settings(mode="paper", equity=100000.0, api_key="k", secret_key="s")


@pytest.fixture
def settings_live():
    return Settings(mode="live", equity=100000.0, api_key="k", secret_key="s")


@pytest.fixture
def fake_client():
    return FakeTradingClient()


def test_paper_mode_never_requires_a_live_confirmation(settings, fake_client):
    Broker(settings, client=fake_client)


def test_live_requires_confirmation(settings_live, monkeypatch, fake_client):
    monkeypatch.delenv("ALPACA_LIVE_CONFIRM", raising=False)
    with pytest.raises(RuntimeError, match="ALPACA_LIVE_CONFIRM"):
        Broker(settings_live, client=fake_client)


def test_live_allowed_with_confirmation(settings_live, monkeypatch, fake_client):
    monkeypatch.setenv("ALPACA_LIVE_CONFIRM", "I_UNDERSTAND")
    Broker(settings_live, client=fake_client)


def test_account_equity_parses_a_string(settings, fake_client):
    b = Broker(settings, client=fake_client)
    assert b.account_equity() == pytest.approx(104321.55)


def test_positions_are_parsed(settings, fake_client):
    b = Broker(settings, client=fake_client)
    positions = b.positions()
    assert len(positions) == 1
    assert positions[0].symbol == "AAPL"
    assert positions[0].qty == pytest.approx(10.0)


def test_market_open_reads_the_clock(settings, fake_client):
    b = Broker(settings, client=fake_client)
    assert b.is_market_open() is False


def test_stock_entry_has_stop_leg(settings, fake_client, monkeypatch):
    monkeypatch.setattr("trades_ai.broker.alpaca.MarketOrderRequest", FakeOrderData)

    b = Broker(settings, client=fake_client)
    b.submit_entry("AAPL", 10, 95.0, "coid-1")

    order = fake_client.submitted[0]
    assert order.order_class == "bracket"
    assert order.stop_loss.stop_price == 95.0
    assert order.client_order_id == "coid-1"
    assert order.qty == 10


def test_crypto_entry_has_no_stop_leg(settings, fake_client, monkeypatch):
    monkeypatch.setattr("trades_ai.broker.alpaca.MarketOrderRequest", FakeOrderData)

    b = Broker(settings, client=fake_client)
    b.submit_entry("BTC/USD", 0.01, 49000.0, "coid-2")

    order = fake_client.submitted[0]
    assert order.order_class == "simple"
    assert getattr(order, "stop_loss", None) is None
    assert order.client_order_id == "coid-2"


def test_exit_is_a_market_sell(settings, fake_client, monkeypatch):
    monkeypatch.setattr("trades_ai.broker.alpaca.MarketOrderRequest", FakeOrderData)

    b = Broker(settings, client=fake_client)
    b.submit_exit("AAPL", 10, "coid-3")

    order = fake_client.submitted[0]
    assert order.side == "sell"
    assert order.qty == 10
    assert order.client_order_id == "coid-3"


def test_submit_entry_rejects_non_positive_qty(settings, fake_client):
    b = Broker(settings, client=fake_client)
    with pytest.raises(ValueError):
        b.submit_entry("AAPL", 0, 95.0, "coid-4")

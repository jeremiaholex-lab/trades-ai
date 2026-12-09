from datetime import date as date_cls, timezone, datetime as dt

from datetime import timezone, datetime as dt

import pytest

from trades_ai.broker.alpaca import Position
from trades_ai.journal.trade_log import Journal
from trades_ai.report.daily import build_daily_report, write_report


TODAY = dt.now(timezone.utc).strftime("%Y-%m-%d")


def today() -> str:
    """UTC day, computed per call so a midnight rollover cannot break it."""
    return dt.now(timezone.utc).strftime("%Y-%m-%d")


class FakeBroker:
    def __init__(self, equity=101250.0, positions=None):
        self._equity = equity
        self._positions = positions or []

    def account_equity(self):
        return self._equity

    def positions(self):
        return self._positions


@pytest.fixture
def journal(tmp_path):
    j = Journal(tmp_path / "j.sqlite")
    j.record(
        "order_submitted",
        "AAPL",
        {"client_order_id": "coid-1", "qty": 100, "price": 150.0, "stop_price": 140.0},
        "breakout entry",
    )
    j.record(
        "order_filled",
        "AAPL",
        {"client_order_id": "coid-1", "qty": 100, "entry": 150.0, "exit": 162.5, "pnl": 1250.0},
        "take profit",
    )
    j.record("veto", "TSLA", {"tags": ["rule_veto", "halt"]}, "rule-based veto: news mentions 'halt'")
    j.record("error", "-", {}, "data vendor timeout")
    return j


def test_report_has_every_section(journal):
    broker = FakeBroker(
        positions=[Position(symbol="MSFT", qty=10, avg_entry_price=300.0, market_value=3100.0)]
    )

    report = build_daily_report(journal, broker, TODAY)

    assert f"# Trading report {today()}" in report
    assert "## Summary" in report
    assert "## Trades" in report
    assert "## Open positions" in report
    assert "## Vetoes" in report
    assert "## Errors" in report


def test_report_names_the_veto_reason(journal):
    report = build_daily_report(journal, FakeBroker(), TODAY)
    assert "rule-based veto" in report
    assert "TSLA" in report


def test_report_shows_the_error(journal):
    report = build_daily_report(journal, FakeBroker(), TODAY)
    assert "data vendor timeout" in report


def test_report_shows_trades_and_equity(journal):
    report = build_daily_report(journal, FakeBroker(equity=101250.0), TODAY)
    assert "AAPL" in report
    assert "101250.00" in report or "101,250.00" in report


def test_write_report_creates_a_dated_file(journal, tmp_path):
    path = write_report("# hi", out_dir=tmp_path, date=TODAY)
    assert path.exists()
    assert path.name == f"{today()}.md"
    assert path.read_text(encoding="utf-8") == "# hi"


def test_empty_journal_still_produces_a_report(tmp_path):
    empty = Journal(tmp_path / "empty.sqlite")
    report = build_daily_report(empty, FakeBroker(), TODAY)
    assert "No trades" in report or "no trades" in report.lower()

def test_report_only_covers_the_named_day(journal, tmp_path):
    old = Journal(tmp_path / "old.sqlite")
    old.record("order_submitted", "OLD", {"client_order_id": "x", "qty": 1}, "ancient")

    report = build_daily_report(old, FakeBroker(), "1999-01-01")

    assert "Trades opened: 0" in report
    assert "OLD" not in report


def test_report_says_when_the_broker_is_unreachable(journal):
    report = build_daily_report(journal, None, TODAY, broker_error="api down")

    assert "BROKER UNREACHABLE" in report
    assert "api down" in report
    assert "Flat." not in report
    # trades still shown: they come from the journal, not the broker
    assert "AAPL" in report

import pytest

from trades_ai.journal.trade_log import DuplicateOrderError, Journal


@pytest.fixture
def journal(tmp_path):
    return Journal(tmp_path / "journal.sqlite")


def test_record_and_read_back(journal):
    journal.record("signal", "AAPL", {"strategy": "breakout"}, "closed above 20d high")

    events = journal.events()

    assert len(events) == 1
    assert events[0].kind == "signal"
    assert events[0].symbol == "AAPL"
    assert events[0].payload == {"strategy": "breakout"}
    assert events[0].reason == "closed above 20d high"
    assert events[0].id >= 1


def test_filter_by_kind(journal):
    journal.record("signal", "AAPL", {}, "")
    journal.record("veto", "AAPL", {}, "halted")
    journal.record("veto", "TSLA", {}, "lawsuit")

    vetoes = journal.events(kind="veto")

    assert len(vetoes) == 2
    assert {e.symbol for e in vetoes} == {"AAPL", "TSLA"}


def test_events_are_ordered_oldest_first(journal):
    journal.record("signal", "AAPL", {}, "1")
    journal.record("signal", "MSFT", {}, "2")

    events = journal.events()

    assert [e.symbol for e in events] == ["AAPL", "MSFT"]


def test_duplicate_client_order_id_raises(journal):
    journal.record("order_submitted", "AAPL", {"client_order_id": "coid-1"}, "")

    with pytest.raises(DuplicateOrderError):
        journal.record("order_submitted", "AAPL", {"client_order_id": "coid-1"}, "")


def test_has_client_order_id(journal):
    assert journal.has_client_order_id("coid-1") is False
    journal.record("order_submitted", "AAPL", {"client_order_id": "coid-1"}, "")
    assert journal.has_client_order_id("coid-1") is True


def test_events_since_filter(journal):
    first = journal.record("signal", "AAPL", {}, "")
    journal.record("signal", "MSFT", {}, "")

    events = journal.events(since=str(first))

    # since is the id, so only strictly newer rows come back
    assert [e.symbol for e in events] == ["MSFT"]


def test_journal_survives_reopen(tmp_path):
    path = tmp_path / "journal.sqlite"
    Journal(path).record("signal", "AAPL", {}, "one")

    reopened = Journal(path)

    assert len(reopened.events()) == 1

def test_events_can_be_filtered_to_a_single_day(journal):
    today = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).date().isoformat()
    journal.record("signal", "AAPL", {}, "")

    assert len(journal.events(on_date=today)) == 1
    assert journal.events(on_date="1999-01-01") == []

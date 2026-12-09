"""Dashboard server: summary shape from journal+broker, health, static page,
AI panel data gating. Read-only: no mutating endpoints exist."""

import json
import threading
from pathlib import Path
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from trades_ai.config import Settings
from trades_ai.dashboard.server import DashboardConfig, create_server
from trades_ai.journal.trade_log import Journal


class FakeBroker:
    def account_equity(self):
        return 100250.0

    def day_pnl(self):
        return 250.0

    def positions(self):
        return [SimpleNamespace(symbol="AAPL", qty=10.0, avg_entry_price=500.0, market_value=5100.0)]

    def open_order_symbols(self):
        return {"AAPL"}


def _seed_journal(path: Path) -> None:
    journal = Journal(path)
    journal.record("heartbeat", "-", {"actions": 1}, "cycle complete")
    journal.record("signal", "AAPL", {"strategy": "breakout", "price": 500.0}, "breakout signal")
    journal.record("order_submitted", "AAPL",
                   {"client_order_id": "AAPL-1", "qty": 10.0, "price": 500.0, "stop_price": 490.0, "strategy": "breakout"},
                   "breakout entry")
    journal.record("order_filled", "AAPL",
                   {"client_order_id": "AAPL-1", "qty": 10.0, "entry": 500.0, "exit": 505.0, "pnl": 50.0}, "closed")
    journal.record("order_filled", "AAPL",
                   {"client_order_id": "AAPL-2", "qty": 10.0, "entry": 505.0, "exit": 502.5, "pnl": -25.0}, "closed")
    journal.record("veto", "TSLA", {"tags": ["rule_veto"]}, "trading halted")
    journal.record("ai_decision", "AAPL",
                   {"action": "ENTER", "symbol": "AAPL", "strategy": "breakout",
                    "parameter_set": "lookback20_atr2", "confidence": 0.7,
                    "thesis": "clean tape", "evidence": ["candidate:AAPL"],
                    "accepted": True, "rejection_reason": None,
                    "execution": {"status": "skipped", "reason": "already_held"}},
                   "ai shadow ENTER accepted=true")
    journal.record("ai_decision", "-",
                   {"action": "NO_TRADE", "symbol": None, "strategy": None,
                    "parameter_set": None, "confidence": 0.0, "thesis": "",
                    "evidence": [], "accepted": False,
                    "rejection_reason": "llm_unavailable:http_503"},
                   "ai shadow NO_TRADE rejected")
    journal.close()


def _start(path, ai_enabled):
    config = DashboardConfig(title="test-dash", journal_path=path, ai_enabled=ai_enabled)
    server = create_server(config, Settings(), host="127.0.0.1", port=0, broker=FakeBroker())
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


@pytest.fixture()
def dash(tmp_path):
    path = tmp_path / "j.sqlite"
    _seed_journal(path)
    server, base = _start(path, ai_enabled=True)
    yield base, path
    server.shutdown()
    server.server_close()


def _get(base, suffix):
    with urllib.request.urlopen(base + suffix, timeout=5) as resp:
        return resp.status, resp.read()


def test_summary_shape_and_numbers(dash):
    base, _path = dash
    status, body = _get(base, "/api/summary")
    assert status == 200
    data = json.loads(body)
    assert data["app_name"] == "test-dash"
    assert data["mode"] == "paper"
    assert data["broker"]["equity"] == 100250.0
    assert data["broker"]["day_pnl"] == 250.0
    assert data["broker"]["positions"][0]["symbol"] == "AAPL"
    j = data["journal"]
    assert j["fills"] == 2
    assert j["realized_pnl"] == 25.0
    assert j["win_rate"] == 0.5
    assert j["profit_factor"] == 2.0
    assert j["last_heartbeat_age_sec"] is not None and j["last_heartbeat_age_sec"] < 60
    assert j["equity_series"][-1]["equity"] == 100250.0  # live broker point appended
    assert j["recent"][0]["kind"] == "ai_decision"  # newest first


def test_ai_summary_when_enabled(dash):
    base, _path = dash
    _status, body = _get(base, "/api/summary")
    ai = json.loads(body)["ai"]
    assert ai["available"] is True
    assert ai["total"] == 2 and ai["accepted"] == 1 and ai["rejected"] == 1
    assert ai["by_action"] == {"ENTER": 1}
    assert ai["parameter_usage"] == {"lookback20_atr2": 1}
    assert ai["recent"][0]["accepted"] is False  # rejected seeded last -> newest first
    assert ai["recent"][0]["execution_status"] is None
    assert ai["recent"][1]["execution_status"] == "skipped"
    assert len(ai["series"]) == 2


def test_ai_summary_unavailable_when_disabled(tmp_path):
    path = tmp_path / "j.sqlite"
    _seed_journal(path)
    server, base = _start(path, ai_enabled=False)
    try:
        _status, body = _get(base, "/api/summary")
        assert json.loads(body)["ai"] == {"available": False}
    finally:
        server.shutdown()
        server.server_close()


def test_static_page_and_healthz(dash):
    base, _path = dash
    status, body = _get(base, "/")
    assert status == 200
    assert b"Trading Dashboard" in body and b"eqChart" in body
    status, body = _get(base, "/api/healthz")
    assert status == 200 and body == b"ok"


def test_unknown_path_404(dash):
    base, _path = dash
    with pytest.raises(urllib.error.HTTPError) as excinfo:
        _get(base, "/api/orders/place")  # intentionally not a real route: dashboard is read-only
    assert excinfo.value.code == 404


def test_broker_failure_degrades_to_journal_only(tmp_path):
    class BrokenBroker:
        def account_equity(self):
            raise RuntimeError("down")

        def positions(self):
            raise RuntimeError("down")

    path = tmp_path / "j.sqlite"
    _seed_journal(path)
    config = DashboardConfig(title="test-dash", journal_path=path, ai_enabled=False)
    server = create_server(config, Settings(), host="127.0.0.1", port=0, broker=BrokenBroker())
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        status, body = _get(base, "/api/summary")
        assert status == 200
        data = json.loads(body)
        assert data["broker"] is None
        assert "RuntimeError" in data["broker_error"]
        assert data["journal"]["fills"] == 2  # journal data still served, never fabricated
    finally:
        server.shutdown()
        server.server_close()

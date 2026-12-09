"""Phase 5 paper execution: bounded ENTER/EXIT, risk gating, dedup, dry-run
safety (DRYRUN- ids never burn the real client order id), scheduler wiring."""

import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd

from trades_ai.advisor.llm import Advice
from trades_ai.ai.execution import run_paper_cycle
from trades_ai.config import Settings
from trades_ai.journal.trade_log import Journal
from trades_ai.risk.manager import RiskManager
from trades_ai.runner.scheduler import Runner

NOW = datetime(2026, 1, 10, tzinfo=timezone.utc)


def _bars(closes):
    idx = pd.date_range("2026-01-01", periods=len(closes), freq="D", tz="UTC")
    return pd.DataFrame(
        {
            "open": closes,
            "high": [c * 1.005 for c in closes],
            "low": [c * 0.995 for c in closes],
            "close": closes,
            "volume": [1000.0] * len(closes),
        },
        index=idx,
    )


class FakeMarket:
    def __init__(self, uptrend=True):
        self.uptrend = uptrend
        aapl = [100 * (1.005 ** i) for i in range(60)] if uptrend else [100.0] * 60
        self.bars_by_symbol = {"AAPL": _bars(aapl), "BTC/USD": _bars([100.0] * 60)}

    def bars(self, symbol, timeframe="1Day", lookback_days=365):
        return self.bars_by_symbol.get(symbol, _bars([100.0] * 60))


class FakeFeed:
    def headlines(self, symbol, limit=10):
        return ["Stocks steady in quiet trading"][:limit]


def _pos(symbol="AAPL", qty=10.0):
    return SimpleNamespace(symbol=symbol, qty=qty, avg_entry_price=500.0, market_value=5100.0)


class FakeBroker:
    def __init__(self, positions=None, day_pnl=0.0, market_open=True, fail_entry=False):
        self._positions = positions or []
        self._day_pnl = day_pnl
        self._market_open = market_open
        self._fail_entry = fail_entry
        self.submitted = []
        self.exits = []

    def account_equity(self):
        return 100000.0

    def day_pnl(self):
        return self._day_pnl

    def positions(self):
        return self._positions

    def is_market_open(self):
        return self._market_open

    def open_order_symbols(self):
        return set()

    def submit_entry(self, symbol, qty, stop_price, client_order_id):
        if self._fail_entry:
            raise RuntimeError("broker rejected")
        self.submitted.append((symbol, qty, stop_price, client_order_id))
        return "order-1"

    def submit_exit(self, symbol, qty, client_order_id):
        self.exits.append((symbol, qty, client_order_id))
        return "order-2"


class AllowAdvisor:
    def review(self, symbol, headlines, signal_reason):
        return Advice(allow=True, reason="clean", tags=[])


class StubClient:
    def __init__(self, reply=None, exc=None):
        self.reply = reply
        self.exc = exc

    def complete(self, system, user):
        if self.exc is not None:
            raise self.exc
        return self.reply


def _settings(**overrides):
    base = dict(
        mode="paper",
        equity=100000.0,
        universe_stocks=["AAPL"],
        universe_crypto=["BTC/USD"],
        strategies={
            "breakout": {"enabled": True, "lookback": 20, "atr_stop_mult": 2.0},
            "pullback": {"enabled": False},
            "crypto_momentum": {"enabled": True, "lookback": 20, "atr_stop_mult": 2.0},
        },
        advisor_enabled=False,
        ai_mode="paper",
        llm_model="stub-model",
    )
    base.update(overrides)
    return Settings(**base)


def _enter_reply():
    return json.dumps({
        "action": "ENTER", "symbol": "AAPL", "strategy": "breakout", "confidence": 0.72,
        "thesis": "AAPL top ranked with strong twenty day momentum and clean tape today.",
        "evidence": ["candidate:AAPL", "snapshot:AAPL", "card:breakout:AAPL"],
    })


def _exit_reply():
    return json.dumps({
        "action": "EXIT", "symbol": "AAPL", "strategy": None, "confidence": 0.65,
        "thesis": "Momentum thesis broken and the position should be closed today.",
        "evidence": ["snapshot:AAPL", "account"],
    })


def _run(tmp_path, client, broker=None, settings=None, market=None, dry_run=False):
    journal = Journal(tmp_path / "j.sqlite")
    settings = settings or _settings()
    broker = broker or FakeBroker()
    decision, execution = run_paper_cycle(
        settings, market or FakeMarket(), journal, broker, RiskManager(settings),
        client=client, feed=FakeFeed(), now=NOW, dry_run=dry_run,
    )
    return decision, execution, journal, broker


def test_enter_executes_with_stop_and_journal(tmp_path):
    market = FakeMarket()
    decision, execution, journal, broker = _run(tmp_path, StubClient(reply=_enter_reply()), market=market)
    assert decision.accepted is True and decision.action == "ENTER"
    assert execution["status"] == "submitted" and execution["kind"] == "entry"
    assert len(broker.submitted) == 1
    symbol, qty, stop, coid = broker.submitted[0]
    assert symbol == "AAPL" and qty > 0 and stop < execution["price"]
    last_bar = market.bars_by_symbol["AAPL"].index[-1]
    assert coid == f"AI-AAPL-{last_bar:%Y%m%d}-breakout"

    submitted = [e for e in journal.events() if e.kind == "order_submitted"]
    assert len(submitted) == 1
    assert submitted[0].payload["source"] == "ai"
    assert submitted[0].payload["strategy"] == "breakout"
    ai_events = [e for e in journal.events() if e.kind == "ai_decision"]
    assert ai_events[0].payload["mode"] == "paper"
    assert ai_events[0].payload["execution"]["status"] == "submitted"
    journal.close()


def test_enter_dry_run_never_burns_real_coid(tmp_path):
    market = FakeMarket()
    _, execution, journal, broker = _run(
        tmp_path, StubClient(reply=_enter_reply()), market=market, dry_run=True
    )
    assert execution["status"] == "submitted"
    assert broker.submitted == []
    submitted = [e for e in journal.events() if e.kind == "order_submitted"]
    assert submitted[0].payload["client_order_id"].startswith("DRYRUN-AI-AAPL-")
    real_coid = execution["client_order_id"].removeprefix("DRYRUN-")
    assert journal.has_client_order_id(real_coid) is False
    journal.close()


def test_enter_skipped_when_already_held(tmp_path):
    broker = FakeBroker(positions=[_pos()])
    _, execution, journal, broker = _run(tmp_path, StubClient(reply=_enter_reply()), broker=broker)
    assert execution["status"] == "skipped" and execution["reason"] == "already_held"
    assert broker.submitted == []
    journal.close()


def test_enter_skipped_on_daily_halt(tmp_path):
    broker = FakeBroker(day_pnl=-5000.0)  # beyond the 3% daily limit on 100k
    _, execution, journal, broker = _run(tmp_path, StubClient(reply=_enter_reply()), broker=broker)
    assert execution["status"] == "skipped" and execution["reason"] == "daily_halt"
    assert broker.submitted == []
    journal.close()


def test_enter_risk_rejected_at_max_positions(tmp_path):
    settings = _settings(max_positions=0)
    _, execution, journal, broker = _run(tmp_path, StubClient(reply=_enter_reply()), settings=settings)
    assert execution["status"] == "risk_rejected"
    assert "max positions" in execution["reason"]
    assert broker.submitted == []
    journal.close()


def test_enter_skipped_when_stock_market_closed(tmp_path):
    broker = FakeBroker(market_open=False)
    _, execution, journal, broker = _run(tmp_path, StubClient(reply=_enter_reply()), broker=broker)
    assert execution["status"] == "skipped" and execution["reason"] == "market_closed"
    journal.close()


def test_enter_duplicate_coid_after_prior_closed_trade(tmp_path):
    market = FakeMarket()
    last_bar = market.bars_by_symbol["AAPL"].index[-1]
    coid = f"AI-AAPL-{last_bar:%Y%m%d}-breakout"
    journal = Journal(tmp_path / "j.sqlite")
    journal.record("order_submitted", "AAPL",
                   {"client_order_id": coid, "qty": 5, "price": 100.0, "stop_price": 95.0,
                    "strategy": "breakout", "source": "ai"}, "prior ai entry")
    journal.record("order_filled", "AAPL", {"pnl": 10.0}, "prior trade closed")
    settings = _settings()
    broker = FakeBroker()
    _, execution = run_paper_cycle(
        settings, market, journal, broker, RiskManager(settings),
        client=StubClient(reply=_enter_reply()), feed=FakeFeed(), now=NOW, dry_run=False,
    )
    assert execution["status"] == "skipped" and execution["reason"] == "duplicate_order"
    assert broker.submitted == []
    journal.close()


def test_broker_submit_failure_is_journaled_not_raised(tmp_path):
    broker = FakeBroker(fail_entry=True)
    _, execution, journal, _ = _run(tmp_path, StubClient(reply=_enter_reply()), broker=broker)
    assert execution["status"] == "failed"
    assert execution["error_type"] == "RuntimeError"
    assert "order_failed" in [e.kind for e in journal.events()]
    journal.close()


def test_rejected_decision_executes_nothing(tmp_path):
    _, execution, journal, broker = _run(
        tmp_path, StubClient(exc=RuntimeError("llm down"))
    )
    assert execution["status"] == "not_attempted"
    assert execution["reason"].startswith("decision_rejected")
    assert broker.submitted == [] and broker.exits == []
    journal.close()


def _seed_ai_entry(journal, source="ai"):
    payload = {
        "client_order_id": "AI-AAPL-20260101-breakout", "qty": 10.0, "price": 500.0,
        "stop_price": 490.0, "strategy": "breakout", "source": source,
    }
    journal.record("order_submitted", "AAPL", payload, "seeded entry")
    return payload


def test_exit_executes_ai_opened_position(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    _seed_ai_entry(journal)
    settings = _settings()
    broker = FakeBroker(positions=[_pos()])
    decision, execution = run_paper_cycle(
        settings, FakeMarket(), journal, broker, RiskManager(settings),
        client=StubClient(reply=_exit_reply()), feed=FakeFeed(), now=NOW, dry_run=False,
    )
    assert decision.accepted is True and decision.action == "EXIT"
    assert execution["status"] == "submitted" and execution["kind"] == "exit"
    assert broker.exits == [("AAPL", 10.0, "AI-AAPL-20260101-breakout-ai-exit")]
    journal.close()


def test_exit_refused_for_baseline_position(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    seeded = {
        "client_order_id": "AAPL-20260101-breakout", "qty": 10.0, "price": 500.0,
        "stop_price": 490.0, "strategy": "breakout",
    }
    journal.record("order_submitted", "AAPL", seeded, "baseline entry")
    settings = _settings()
    broker = FakeBroker(positions=[_pos()])
    _, execution = run_paper_cycle(
        settings, FakeMarket(), journal, broker, RiskManager(settings),
        client=StubClient(reply=_exit_reply()), feed=FakeFeed(), now=NOW, dry_run=False,
    )
    assert execution["status"] == "skipped" and execution["reason"] == "not_ai_opened"
    assert broker.exits == []
    journal.close()


def test_exit_skipped_when_flat(tmp_path):
    _, execution, journal, broker = _run(tmp_path, StubClient(reply=_exit_reply()))
    assert execution["status"] == "skipped" and execution["reason"] == "not_held"
    assert broker.exits == []
    journal.close()


def test_scheduler_paper_dry_run_would_submit(tmp_path):
    settings = _settings(ai_mode="paper")
    journal = Journal(tmp_path / "j.sqlite")
    broker = FakeBroker()
    runner = Runner(
        settings, FakeMarket(uptrend=False), broker, RiskManager(settings), AllowAdvisor(), journal,
        ai_client=StubClient(reply=_enter_reply()), ai_feed=FakeFeed(),
    )
    actions = runner.cycle(now=NOW, dry_run=True)
    assert any(a.startswith("would submit AI AAPL") for a in actions)
    assert broker.submitted == []  # dry run: executor journals, broker untouched
    ai_events = [e for e in journal.events() if e.kind == "ai_decision"]
    assert ai_events[0].payload["mode"] == "paper"
    assert ai_events[0].payload["execution"]["status"] == "submitted"
    journal.close()

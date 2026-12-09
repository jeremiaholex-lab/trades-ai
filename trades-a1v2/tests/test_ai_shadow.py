"""Phase 3 shadow mode: journaling, scheduler zero-impact, failure isolation,
config parsing, and the daily-report AI section."""

import json
from datetime import datetime, timezone

import pandas as pd
import pytest

from trades_ai.advisor.llm import Advice, summarize_events
from trades_ai.ai.client import LLMUnavailable
from trades_ai.ai.shadow import run_shadow_cycle
from trades_ai.config import ConfigError, Settings, load_settings
from trades_ai.journal.trade_log import Journal
from trades_ai.report.daily import build_daily_report
from trades_ai.risk.manager import RiskManager
from trades_ai.runner.scheduler import Runner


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


def _flat_bars(n=60):
    return _bars([100.0] * n)


class FakeMarket:
    def __init__(self):
        self.bars_by_symbol = {
            "AAPL": _bars([100 * (1.005 ** i) for i in range(60)]),
            "BTC/USD": _flat_bars(),
        }

    def bars(self, symbol, timeframe="1Day", lookback_days=365):
        return self.bars_by_symbol.get(symbol, _flat_bars())


class FakeFeed:
    def headlines(self, symbol, limit=10):
        return ["Stocks steady in quiet trading"][:limit]


class FakeBroker:
    def __init__(self, positions=None):
        self._positions = positions or []
        self.submitted = []
        self.exits = []

    def account_equity(self):
        return 100000.0

    def day_pnl(self):
        return 0.0

    def positions(self):
        return self._positions

    def is_market_open(self):
        return True

    def open_order_symbols(self):
        return {p.symbol for p in self._positions}

    def submit_entry(self, symbol, qty, stop_price, client_order_id):
        self.submitted.append((symbol, qty, stop_price, client_order_id))
        return "order-1"

    def submit_exit(self, symbol, qty, client_order_id):
        self.exits.append((symbol, qty, client_order_id))
        return "order-2"


class ThrowingBroker(FakeBroker):
    def account_equity(self):
        raise RuntimeError("broker down")


class AllowAdvisor:
    def review(self, symbol, headlines, signal_reason):
        return Advice(allow=True, reason="clean", tags=[])


class StubClient:
    def __init__(self, reply=None, exc=None):
        self.reply = reply
        self.exc = exc
        self.calls = 0

    def complete(self, system, user):
        self.calls += 1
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
        ai_mode="shadow",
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


# --- run_shadow_cycle -------------------------------------------------------

def test_shadow_cycle_journals_accepted_decision(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    decision = run_shadow_cycle(
        _settings(), FakeMarket(), journal, FakeBroker(),
        client=StubClient(reply=_enter_reply()), feed=FakeFeed(),
        now=datetime(2026, 1, 10, tzinfo=timezone.utc),
    )
    assert decision.accepted is True and decision.action == "ENTER"
    events = [e for e in journal.events() if e.kind == "ai_decision"]
    assert len(events) == 1
    p = events[0].payload
    assert p["mode"] == "shadow"
    assert p["action"] == "ENTER" and p["symbol"] == "AAPL" and p["strategy"] == "breakout"
    assert p["confidence"] == 0.72
    assert p["prompt_version"] == "v1"
    assert p["model"] == "stub-model"
    assert len(p["prompt_hash"]) == 64
    assert "AAPL" in p["candidates"]
    assert p["regimes"]["AAPL"] == "TREND_UP"
    journal.close()


def test_shadow_cycle_journals_llm_failure_closed(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    decision = run_shadow_cycle(
        _settings(), FakeMarket(), journal, FakeBroker(),
        client=StubClient(exc=LLMUnavailable("http_503")), feed=FakeFeed(),
    )
    assert decision.accepted is False and decision.action == "NO_TRADE"
    events = [e for e in journal.events() if e.kind == "ai_decision"]
    assert events[0].payload["accepted"] is False
    assert events[0].payload["rejection_reason"].startswith("llm_unavailable")
    journal.close()


def test_shadow_cycle_packet_error_is_journaled_not_raised(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    decision = run_shadow_cycle(
        _settings(), FakeMarket(), journal, ThrowingBroker(),
        client=StubClient(reply=_enter_reply()), feed=FakeFeed(),
    )
    assert decision.accepted is False
    assert decision.rejection_reason.startswith("packet_error")
    events = [e for e in journal.events() if e.kind == "ai_decision"]
    assert len(events) == 1
    journal.close()


# --- scheduler integration ---------------------------------------------------

def _runner(tmp_path, settings, client, broker=None):
    journal = Journal(tmp_path / "j.sqlite")
    broker = broker or FakeBroker()
    runner = Runner(
        settings, FakeMarket(), broker, RiskManager(settings), AllowAdvisor(), journal,
        ai_client=client, ai_feed=FakeFeed(),
    )
    return runner, journal, broker


def test_scheduler_shadow_runs_and_baseline_unaffected(tmp_path):
    settings = _settings(ai_mode="shadow")
    client = StubClient(reply=_enter_reply())
    runner, journal, broker = _runner(tmp_path, settings, client)
    actions = runner.cycle(now=datetime(2026, 1, 10, tzinfo=timezone.utc), dry_run=True)
    assert any(a.startswith("ai_shadow ENTER AAPL") for a in actions)
    assert client.calls == 1
    kinds = [e.kind for e in journal.events()]
    assert "ai_decision" in kinds and "heartbeat" in kinds
    assert broker.submitted == []  # dry run: nothing actually submitted
    journal.close()


def test_scheduler_ai_off_never_calls_client(tmp_path):
    settings = _settings(ai_mode="off")

    class Exploding:
        def complete(self, system, user):
            raise AssertionError("AI client must not be called when ai.mode=off")

    runner, journal, _ = _runner(tmp_path, settings, Exploding())
    actions = runner.cycle(now=datetime(2026, 1, 10, tzinfo=timezone.utc), dry_run=True)
    assert not any(a.startswith("ai_shadow") for a in actions)
    assert "ai_decision" not in [e.kind for e in journal.events()]
    journal.close()


def test_scheduler_shadow_client_crash_still_completes_cycle(tmp_path):
    settings = _settings(ai_mode="shadow")
    client = StubClient(exc=RuntimeError("boom"))
    runner, journal, _ = _runner(tmp_path, settings, client)
    actions = runner.cycle(now=datetime(2026, 1, 10, tzinfo=timezone.utc), dry_run=True)
    assert any(a.startswith("ai_shadow NO_TRADE") for a in actions)
    assert "heartbeat" in [e.kind for e in journal.events()]
    journal.close()


def test_scheduler_getattr_default_for_legacy_settings(tmp_path):
    # A settings-like object without ai_mode must behave as off (defensive).
    settings = _settings()
    del settings.ai_mode  # dataclass attr removed -> getattr default path
    runner, journal, _ = _runner(tmp_path, settings, StubClient(reply=_enter_reply()))
    actions = runner.cycle(now=datetime(2026, 1, 10, tzinfo=timezone.utc), dry_run=True)
    assert not any(a.startswith("ai_shadow") for a in actions)
    journal.close()


# --- config ------------------------------------------------------------------

def test_ai_mode_default_off_and_yaml_parsing(tmp_path):
    assert Settings().ai_mode == "off"
    cfg = tmp_path / "settings.yaml"
    cfg.write_text("mode: paper\nai:\n  mode: shadow\n", encoding="utf-8")
    assert load_settings(cfg).ai_mode == "shadow"


def test_ai_mode_invalid_rejected(tmp_path):
    cfg = tmp_path / "settings.yaml"
    cfg.write_text("mode: paper\nai:\n  mode: yolo\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_settings(cfg)


def test_ai_mode_bare_off_yaml_bool_coerced(tmp_path):
    # YAML 1.1: bare `off` parses as boolean False - loader must read it as "off".
    cfg = tmp_path / "settings.yaml"
    cfg.write_text("mode: paper\nai:\n  mode: off\n", encoding="utf-8")
    assert load_settings(cfg).ai_mode == "off"


# --- report ------------------------------------------------------------------

def test_daily_report_ai_section(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    journal.record("ai_decision", "AAPL", {
        "action": "ENTER", "strategy": "breakout", "confidence": 0.72,
        "thesis": "top ranked | clean tape", "accepted": True, "rejection_reason": None,
    }, "ai shadow ENTER accepted=true")
    journal.record("ai_decision", "-", {
        "action": "NO_TRADE", "strategy": None, "confidence": 0.0,
        "thesis": "", "accepted": False, "rejection_reason": "llm_unavailable:http_503",
    }, "ai shadow NO_TRADE rejected")
    today = datetime.now(timezone.utc).date().isoformat()
    text = build_daily_report(journal, FakeBroker(), today)
    assert "## AI shadow decisions" in text
    assert "Decisions: 2 (accepted 1, rejected 1)" in text
    assert "top ranked / clean tape" in text  # pipe escaped
    journal.close()


def test_daily_report_ai_section_empty(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    today = datetime.now(timezone.utc).date().isoformat()
    text = build_daily_report(journal, FakeBroker(), today)
    assert "No AI decisions today" in text
    journal.close()


def test_summarize_skips_ai_decisionnoise(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    journal.record("ai_decision", "AAPL", {"action": "ENTER"}, "x")
    assert summarize_events(journal.events()) == "No activity to summarize."
    journal.close()

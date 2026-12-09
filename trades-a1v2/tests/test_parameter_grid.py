"""Phase 6: parameter grid parsing/compute, AI selection validation,
execution applying selected parameters, scheduler exits honoring them."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from trades_ai.advisor.llm import Advice
from trades_ai.ai.decision import decide
from trades_ai.ai.execution import run_paper_cycle
from trades_ai.ai.prompt import DecisionPacket
from trades_ai.config import Settings
from trades_ai.journal.trade_log import Journal
from trades_ai.risk.manager import RiskManager
from trades_ai.runner.scheduler import Runner
from trades_ai.strategies.breakout import BreakoutStrategy
from trades_ai.tools.account_state import AccountState
from trades_ai.tools.journal_stats import compute_stats
from trades_ai.tools.market_snapshot import REGIME_TREND_UP, MarketSnapshot
from trades_ai.tools.parameter_grid import (
    DEFAULT_PARAMETERS,
    GRID,
    ParameterCard,
    ParameterSet,
    approved_parameter_sets,
    compute_parameter_cards,
    load_parameter_grid,
)
from trades_ai.tools.scanner import Candidate
from trades_ai.tools.strategy_cards import StrategyCard

NOW = datetime(2026, 1, 10, tzinfo=timezone.utc)
GRID_PATH = Path(__file__).resolve().parents[1] / "PARAMETER_GRID.md"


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


# --- grid definition + recorded backtest file -------------------------------

def test_grid_definition_and_labels():
    labels = {p.label for p in GRID}
    assert labels == {
        "lookback20_atr1.5", "lookback20_atr2", "lookback20_atr2.5",
        "lookback55_atr1.5", "lookback55_atr2", "lookback55_atr2.5",
    }
    assert DEFAULT_PARAMETERS.label == "lookback20_atr2"
    assert ParameterSet(55, 2.5).label == "lookback55_atr2.5"


def test_load_parameter_grid_real_file():
    cards = load_parameter_grid(GRID_PATH)
    assert len(cards) == 30
    enabled = [c for c in cards if c.enabled]
    assert len(enabled) == 29
    disabled = {(c.strategy, c.symbol, c.label) for c in cards if not c.enabled}
    assert disabled == {("breakout", "QQQ", "lookback55_atr1.5")}

    default_spy = [c for c in cards if c.strategy == "breakout" and c.symbol == "SPY"
                   and c.label == "lookback20_atr2"][0]
    assert default_spy.trades == 20
    assert default_spy.expectancy_r == pytest.approx(0.148, abs=0.002)
    assert default_spy.regime_stats  # segments parsed from the recorded file
    assert "RANGE" in default_spy.regime_stats


def test_approved_parameter_sets_per_symbol():
    cards = load_parameter_grid(GRID_PATH)
    assert len(approved_parameter_sets(cards, "breakout", "SPY")) == 6
    assert len(approved_parameter_sets(cards, "breakout", "QQQ")) == 5  # one disabled
    assert len(approved_parameter_sets(cards, "crypto_momentum", "BTC/USD")) == 6


def test_compute_cards_with_fake_bars_and_segments():
    bars = _bars([100 * (1.004 ** i) for i in range(120)])
    cards = compute_parameter_cards(
        Settings(),
        specs=[("breakout", "SPY")],
        grid=(ParameterSet(20, 2.0), ParameterSet(55, 1.5)),
        bars_provider=lambda symbol: bars,
    )
    assert [c.label for c in cards] == ["lookback20_atr2", "lookback55_atr1.5"]
    for card in cards:
        # Every trade is assigned exactly one signal-bar regime.
        assert sum(n for n, _exp in card.regime_stats.values()) == card.trades


# --- decision validation -----------------------------------------------------

def _packet(**overrides):
    snap = MarketSnapshot(
        symbol="SPY", as_of="2026-01-01T00:00:00+00:00", close=500.0, bars_used=60,
        ret_5d=0.01, ret_20d=0.05, atr_14=10.0, atr_pct=0.02, atr_pct_percentile=0.5,
        dist_to_20d_high_pct=-0.01, slope_20d_per_day=0.003, regime=REGIME_TREND_UP,
    )
    cand = Candidate("SPY", 0.9, 2.5, 0.05, 1e9, REGIME_TREND_UP, False, 500.0)
    base = dict(
        candidates=(cand,),
        snapshots={"SPY": snap},
        news={},
        journal_stats=compute_stats([]),
        strategy_cards=(StrategyCard("breakout", "SPY", 20, 0.45, 0.148, 1.35, 4.53, 2.87, True),),
        parameter_cards=(
            ParameterCard("breakout", "SPY", ParameterSet(20, 2.0), 20, 0.45, 0.148, 1.35, 4.53, 2.87, True),
            ParameterCard("breakout", "SPY", ParameterSet(55, 2.5), 9, 0.4, 0.334, 1.5, 5.0, 3.0, True),
        ),
        account=AccountState(100000.0, (), 0, 5, True, None),
        as_of="2026-01-01T00:00:00+00:00",
    )
    base.update(overrides)
    return DecisionPacket(**base)


class StubClient:
    def __init__(self, reply):
        self.reply = reply

    def complete(self, system, user):
        return self.reply


def _enter(**overrides):
    payload = {
        "action": "ENTER", "symbol": "SPY", "strategy": "breakout",
        "parameter_set": "lookback55_atr2.5", "confidence": 0.72,
        "thesis": "SPY strong setup with clean tape and momentum today overall.",
        "evidence": ["candidate:SPY", "snapshot:SPY"],
    }
    payload.update(overrides)
    return json.dumps(payload)


def test_decision_accepts_proven_parameter_set():
    d = decide(_packet(), StubClient(_enter()))
    assert d.accepted is True
    assert d.parameter_set == "lookback55_atr2.5"


def test_decision_rejects_unproven_parameter_set():
    reply = _enter(parameter_set="lookback55_atr1.5")  # not in packet's proven sets
    d = decide(_packet(), StubClient(reply))
    assert d.accepted is False
    assert d.rejection_reason == "allowlist:parameter_not_proven"


def test_decision_without_parameter_set_still_accepted():
    payload = json.loads(_enter())
    del payload["parameter_set"]
    d = decide(_packet(), StubClient(json.dumps(payload)))
    assert d.accepted is True and d.parameter_set is None


# --- execution applies selected parameters -----------------------------------

class FakeMarket:
    def __init__(self, bars_by_symbol):
        self.bars_by_symbol = bars_by_symbol

    def bars(self, symbol, timeframe="1Day", lookback_days=365):
        return self.bars_by_symbol.get(symbol, _bars([100.0] * 60))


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
        return set()

    def submit_entry(self, symbol, qty, stop_price, client_order_id):
        self.submitted.append((symbol, qty, stop_price, client_order_id))
        return "order-1"

    def submit_exit(self, symbol, qty, client_order_id):
        self.exits.append((symbol, qty, client_order_id))
        return "order-2"


class AllowAdvisor:
    def review(self, symbol, headlines, signal_reason):
        return Advice(allow=True, reason="clean", tags=[])


def _settings(**overrides):
    base = dict(
        mode="paper", equity=100000.0,
        universe_stocks=["AAPL"], universe_crypto=["BTC/USD"],
        strategies={
            "breakout": {"enabled": True, "lookback": 20, "atr_stop_mult": 2.0},
            "pullback": {"enabled": False},
            "crypto_momentum": {"enabled": True, "lookback": 20, "atr_stop_mult": 2.0},
        },
        advisor_enabled=False, ai_mode="paper", llm_model="stub-model",
    )
    base.update(overrides)
    return Settings(**base)


def test_execution_uses_selected_parameters_for_stop(tmp_path):
    bars = _bars([100 * (1.005 ** i) for i in range(60)])
    market = FakeMarket({"AAPL": bars, "BTC/USD": _bars([100.0] * 60)})
    journal = Journal(tmp_path / "j.sqlite")
    broker = FakeBroker()
    settings = _settings()
    reply = json.dumps({
        "action": "ENTER", "symbol": "AAPL", "strategy": "breakout",
        "parameter_set": "lookback55_atr2.5", "confidence": 0.72,
        "thesis": "AAPL top ranked with strong twenty day momentum and clean tape today.",
        "evidence": ["candidate:AAPL", "snapshot:AAPL", "card:breakout:AAPL"],
    })
    decision, execution = run_paper_cycle(
        settings, market, journal, broker, RiskManager(settings),
        client=StubClient(reply), feed=FakeFeed(), now=NOW, dry_run=False,
    )
    assert decision.accepted is True and decision.parameter_set == "lookback55_atr2.5"
    assert execution["status"] == "submitted"
    assert execution["parameters"] == {"lookback": 55, "atr_stop_mult": 2.5}

    expected_stop = BreakoutStrategy(lookback=55, atr_stop_mult=2.5).stop_price(bars, len(bars) - 1)
    default_stop = BreakoutStrategy(lookback=20, atr_stop_mult=2.0).stop_price(bars, len(bars) - 1)
    assert execution["stop_price"] == pytest.approx(expected_stop)
    assert execution["stop_price"] != pytest.approx(default_stop)

    submitted = [e for e in journal.events() if e.kind == "order_submitted"]
    assert submitted[0].payload["parameters"] == {"lookback": 55, "atr_stop_mult": 2.5}
    assert submitted[0].payload["parameter_set"] == "lookback55_atr2.5"
    journal.close()


def test_scheduler_exit_uses_journaled_parameters(tmp_path):
    # Series: steady rise, last bar drops 4% - below the 5-bar mean (exit with
    # lookback=5) but still above the 20-bar mean (no exit with defaults).
    closes = [100 + i * (100 / 59) for i in range(60)]
    closes[-1] = 190.0
    bars = _bars(closes)
    market = FakeMarket({"AAPL": bars, "BTC/USD": _bars([100.0] * 60)})
    journal = Journal(tmp_path / "j.sqlite")
    journal.record("order_submitted", "AAPL", {
        "client_order_id": "AI-AAPL-20260101-breakout", "qty": 10.0, "price": 100.0,
        "stop_price": 50.0, "strategy": "breakout", "source": "ai",
        "parameters": {"lookback": 5, "atr_stop_mult": 2.0},
    }, "seeded ai entry with fast parameters")
    settings = _settings()
    broker = FakeBroker(positions=[SimpleNamespace(
        symbol="AAPL", qty=10.0, avg_entry_price=100.0, market_value=1900.0)])
    runner = Runner(settings, market, broker, RiskManager(settings), AllowAdvisor(), journal)

    entries = runner._open_entries()
    assert entries["AAPL"]["parameters"] == {"lookback": 5, "atr_stop_mult": 2.0}

    now = bars.index[-1] + timedelta(days=1)
    actions: list[str] = []
    runner._exited_this_cycle = set()
    runner._manage_exit_signals(now, True, True, actions)
    assert any("would exit AAPL" in a for a in actions)
    journal.close()

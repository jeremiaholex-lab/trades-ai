"""Phase 4 ai-eval: hypothetical simulation, metrics, gate, report, CLI."""

from datetime import timedelta

import pandas as pd
import pytest

from trades_ai.ai.eval import (
    HypotheticalOutcome,
    build_eval_report,
    evaluate_decisions,
    gate_verdict,
    metrics_for_outcomes,
    simulate_hypothetical,
    default_lookback_days,
)
from trades_ai.config import Settings
from trades_ai.journal.trade_log import Event, Journal
from trades_ai.strategies.breakout import BreakoutStrategy


def _segment_bars():
    closes = (
        [100.0] * 30
        + [100 + (i + 1) * (25 / 15) for i in range(15)]  # idx30-44 -> 125
        + [125 + (i + 1) * 1.0 for i in range(10)]  # idx45-54 -> 135
        + [135 - (i + 1) * (40 / 35) for i in range(35)]  # idx55-89 -> 95
    )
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


def test_simulate_closed_trade_next_bar_fill():
    bars = _segment_bars()
    decision_ts = bars.index[43] + timedelta(hours=12)
    out = simulate_hypothetical(str(decision_ts), "AAPL", "breakout", 0.72, bars, Settings(), BreakoutStrategy())
    assert out.status == "closed"
    assert out.entry_ts == bars.index[44].isoformat()  # first bar AFTER decision
    assert out.exit_ts is not None and out.exit_ts > out.entry_ts
    assert out.exit_reason in ("stop", "signal")
    assert out.qty is not None and out.qty > 0
    # Signal exit (close below 20-bar mean) fires during the fade, still
    # above entry: small win, not a stop-out. Stop scenario is below.
    assert out.r_multiple is not None and out.r_multiple > 0


def test_simulate_stop_exit_loss_at_peak():
    bars = _segment_bars()
    decision_ts = bars.index[54] + timedelta(hours=12)  # at the 135 peak
    out = simulate_hypothetical(str(decision_ts), "AAPL", "breakout", 0.72, bars, Settings(), BreakoutStrategy())
    assert out.status == "closed"
    assert out.entry_ts == bars.index[55].isoformat()
    assert out.exit_reason == "stop"
    assert out.r_multiple is not None and out.r_multiple < 0


def test_simulate_open_at_eval():
    bars = _segment_bars().iloc[:55]  # stop before the decline: still rising at end
    decision_ts = bars.index[43] + timedelta(hours=12)
    out = simulate_hypothetical(str(decision_ts), "AAPL", "breakout", 0.72, bars, Settings(), BreakoutStrategy())
    assert out.status == "open"
    assert out.exit_reason == "open_at_eval"
    assert out.pnl is None  # excluded from closed metrics by construction


def test_simulate_no_data_after_last_bar():
    bars = _segment_bars()
    decision_ts = bars.index[-1] + timedelta(days=1)
    out = simulate_hypothetical(str(decision_ts), "AAPL", "breakout", 0.72, bars, Settings(), BreakoutStrategy())
    assert out.status == "no_data"


def _outcome(symbol, pnl, r, confidence, exit_day):
    return HypotheticalOutcome(
        decision_ts="2026-01-01T00:00:00+00:00",
        symbol=symbol,
        strategy="breakout" if "/" not in symbol else "crypto_momentum",
        confidence=confidence,
        status="closed",
        entry_ts="2026-01-02T00:00:00+00:00",
        exit_ts=f"2026-01-{exit_day:02d}T00:00:00+00:00",
        entry_price=100.0,
        exit_price=101.0,
        qty=1.0,
        pnl=pnl,
        r_multiple=r,
        exit_reason="signal",
    )


def test_metrics_for_outcomes_engine_consistent():
    outcomes = [
        _outcome("SPY", -50.0, -0.25, 0.6, 5),
        _outcome("SPY", 100.0, 0.5, 0.8, 3),
        _outcome("SPY", 50.0, 0.25, 0.7, 4),
    ]
    m = metrics_for_outcomes(outcomes, equity=100000.0)
    assert m.trades == 3
    assert m.win_rate == pytest.approx(2 / 3)
    assert m.expectancy_r == pytest.approx(0.5 / 3)
    assert m.profit_factor == pytest.approx(3.0)


def _class_outcomes(symbol, n, r, pnl_each, confidences):
    return [
        _outcome(symbol, pnl_each, r, confidences[i % len(confidences)], (i % 27) + 2)
        for i in range(n)
    ]


def _gate(closed_by_class, span=40.0, baseline=None):
    metrics = {c: metrics_for_outcomes(outs, 100000.0) for c, outs in closed_by_class.items()}
    calibration = {
        "0.5-0.6": [o for outs in closed_by_class.values() for o in outs if o.confidence < 0.7],
        "0.7-1.0": [o for outs in closed_by_class.values() for o in outs if o.confidence >= 0.7],
    }
    return gate_verdict(
        closed_by_class, metrics, span, calibration,
        baseline_expectancy_by_class=baseline if baseline is not None else {"stock": 0.1, "crypto": 0.1},
    )


def test_gate_insufficient_data():
    closed = {"stock": _class_outcomes("SPY", 10, 0.4, 100.0, [0.8]), "crypto": []}
    verdict, checks = _gate(closed)
    assert verdict == "INSUFFICIENT_DATA"
    assert checks["closed_trades>=60"] is False


def test_gate_not_promoted_when_a_class_loses():
    closed = {
        "stock": _class_outcomes("SPY", 35, -0.2, -50.0, [0.55, 0.85]),
        "crypto": _class_outcomes("BTC/USD", 25, 0.3, 75.0, [0.85]),
    }
    verdict, _ = _gate(closed)
    assert verdict == "NOT_PROMOTED"


def test_gate_not_promoted_when_not_beating_baseline():
    # Stock expectancy +0.15R is positive but below the 0.206R baseline blend:
    # positive alone is not enough - the AI must beat doing nothing fancy.
    closed = {
        "stock": _class_outcomes("SPY", 35, 0.15, 37.5, [0.55, 0.85]),
        "crypto": _class_outcomes("BTC/USD", 25, 0.4, 100.0, [0.85]),
    }
    verdict, checks = _gate(closed, baseline={"stock": 0.206, "crypto": 0.312})
    assert verdict == "NOT_PROMOTED"
    assert checks["beats_baseline_expectancy"] is False
    assert checks["calibration_high>low"] is True


def test_gate_promote_candidate_when_all_checks_pass():
    closed = {
        "stock": _class_outcomes("SPY", 35, 0.4, 100.0, [0.55, 0.85]),
        "crypto": _class_outcomes("BTC/USD", 25, 0.3, 75.0, [0.6]),
    }
    verdict, checks = _gate(closed)
    assert verdict == "PROMOTE_CANDIDATE"
    assert all(v is True for v in checks.values())


def _ev(ts, kind, symbol, payload):
    return Event(id=0, ts=ts, kind=kind, symbol=symbol, payload=payload, reason="")


def test_evaluate_decisions_agreement_and_counts():
    bars = _segment_bars()
    decision_ts = str(bars.index[43] + timedelta(hours=12))
    events = [
        _ev(decision_ts, "ai_decision", "AAPL",
            {"action": "ENTER", "symbol": "AAPL", "strategy": "breakout", "confidence": 0.72, "accepted": True}),
        _ev(decision_ts, "ai_decision", "-",
            {"action": "NO_TRADE", "symbol": None, "strategy": None, "confidence": 0.0, "accepted": False}),
        _ev(decision_ts, "order_submitted", "AAPL",
            {"strategy": "breakout", "qty": 5, "dry_run": False}),
        _ev(decision_ts, "order_submitted", "QQQ",
            {"strategy": "breakout", "qty": 5, "dry_run": True}),  # ignored: dry run
    ]
    from pathlib import Path

    from trades_ai.tools.strategy_cards import load_baseline_cards

    baseline = load_baseline_cards(Path(__file__).resolve().parents[1] / "BASELINE.md")
    report = evaluate_decisions(
        events, Settings(), bars_provider=lambda sym: bars,
        generated_at="2026-02-01T00:00:00+00:00", baseline_cards=baseline,
    )
    # Trade-weighted baseline blends from BASELINE.md Phase 0 cards.
    assert report.baseline_expectancy_by_class["stock"] == pytest.approx(0.206, abs=0.002)
    assert report.baseline_expectancy_by_class["crypto"] == pytest.approx(0.312, abs=0.002)
    assert report.decisions_total == 2
    assert report.accepted_enters == 1
    assert report.rejected_decisions == 1
    assert len(report.outcomes) == 1 and report.outcomes[0].status == "closed"
    assert report.baseline_orders == 1
    assert report.agreement_count == 1 and report.agreement_rate == 1.0
    assert report.verdict == "INSUFFICIENT_DATA"

    text = build_eval_report(report)
    assert "# AI shadow evaluation (ai-eval)" in text
    assert "**INSUFFICIENT_DATA**" in text
    assert "### Stocks" in text and "### Crypto" in text
    assert "Calibration" in text


def test_evaluate_empty_events():
    report = evaluate_decisions([], Settings(), bars_provider=lambda s: _segment_bars())
    assert report.decisions_total == 0
    assert report.agreement_rate is None
    assert report.verdict == "INSUFFICIENT_DATA"
    assert default_lookback_days([]) == 120


def test_cli_ai_eval(tmp_path, monkeypatch, capsys):
    journal = Journal(tmp_path / "j.sqlite")
    journal.record("ai_decision", "-", {"action": "NO_TRADE", "accepted": True, "confidence": 0.5,
                                        "symbol": None, "strategy": None, "thesis": "", "evidence": []}, "test")
    journal.close()
    monkeypatch.setenv("JOURNAL_PATH", str(tmp_path / "j.sqlite"))
    cfg = tmp_path / "settings.yaml"
    cfg.write_text("mode: paper\n", encoding="utf-8")

    import trades_ai.runner.main as main_module

    class _FakeMarket:
        def __init__(self, settings=None):
            pass

        def bars(self, symbol, lookback_days=120):
            return _segment_bars()

    monkeypatch.setattr(main_module, "MarketData", _FakeMarket)
    rc = main_module.main(["ai-eval", "--config", str(cfg)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "AI shadow evaluation" in out
    assert "INSUFFICIENT_DATA" in out

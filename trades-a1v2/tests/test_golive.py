"""Phase 8 readiness checker: gate math from journal data, live-switch guard,
and an honest NOT READY on today's thin journal. Flipping live itself is
never tested as an action - only the refusal/gate logic is."""

from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from trades_ai.ai.eval import EvalReport, HypotheticalOutcome
from trades_ai.ai.golive import ai_paper_fills, build_golive_report, evaluate_go_live
from trades_ai.config import Settings
from trades_ai.journal.trade_log import Event, Journal

BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _ev(days, kind, symbol, payload):
    ts = (BASE + timedelta(days=days)).isoformat()
    return Event(id=0, ts=ts, kind=kind, symbol=symbol, payload=payload, reason="")


def _ai_trade(day, pnl=50.0, idx=None):
    idx = day if idx is None else idx
    coid = f"AI-AAPL-{idx:04d}-breakout"
    submitted = _ev(day, "order_submitted", "AAPL", {
        "client_order_id": coid, "qty": 10.0, "price": 100.0,
        "stop_price": 90.0, "strategy": "breakout", "source": "ai",
    })
    filled = _ev(day, "order_filled", "AAPL", {
        "client_order_id": coid, "qty": 10.0, "entry": 100.0,
        "exit": 100.0 + pnl / 10.0, "pnl": pnl,
    })
    return [submitted, filled]


def _ready_events():
    events = []
    for i in range(60):
        events.extend(_ai_trade(day=2 * i, pnl=50.0, idx=i))  # spans ~118 days
    return events


def _promote_eval_report():
    outcomes = tuple(
        HypotheticalOutcome(
            decision_ts="2026-01-01T00:00:00+00:00", symbol="SPY", strategy="breakout",
            confidence=0.8, status="closed",
            entry_ts="2026-01-02T00:00:00+00:00", exit_ts="2026-01-03T00:00:00+00:00",
            entry_price=100.0, exit_price=101.0, qty=1.0, pnl=50.0, r_multiple=0.5,
            exit_reason="signal",
        )
        for _ in range(60)
    )
    return EvalReport(
        generated_at="2026-01-01T00:00:00+00:00",
        decisions_total=60, accepted_decisions=60, rejected_decisions=0,
        accepted_enters=60, model_no_trades=0, model_exits=0, model_holds=0,
        outcomes=outcomes, metrics_by_class={}, calibration={},
        baseline_orders=0, agreement_count=0, agreement_rate=None,
        observation_span_days=40.0,
        gate_checks={"closed_trades>=60": True, "observation>=28d": True,
                     "class_expectancy_pf_dd": True, "calibration_high>low": True,
                     "beats_baseline_expectancy": True},
        verdict="PROMOTE_CANDIDATE",
        baseline_expectancy_by_class={"stock": 0.206, "crypto": 0.312},
    )


def _check(report, name):
    return [c for c in report.checks if c.name == name][0]


@pytest.fixture(autouse=True)
def _no_live_confirm(monkeypatch):
    monkeypatch.delenv("ALPACA_LIVE_CONFIRM", raising=False)


def test_ai_paper_fills_join_and_r():
    events = _ai_trade(0, pnl=50.0)
    fills = ai_paper_fills(events)
    assert len(fills) == 1
    assert fills[0]["pnl"] == 50.0
    assert fills[0]["r_multiple"] == pytest.approx(0.5)  # (105-100)/10 risk per share


def test_ready_when_every_gate_passes():
    report = evaluate_go_live(_ready_events(), Settings(mode="paper"), _promote_eval_report())
    assert report.ready is True
    assert report.paper_ai_closed == 60
    assert report.paper_expectancy_r == pytest.approx(0.5)
    assert report.paper_max_drawdown_pct == pytest.approx(0.0)
    assert all(c.passed for c in report.checks)


def test_not_ready_on_thin_journal():
    events = [_ev(0, "heartbeat", "-", {}), _ev(1, "ai_decision", "-", {"accepted": True})]
    from trades_ai.ai.eval import evaluate_decisions

    eval_report = evaluate_decisions([], Settings(), bars_provider=lambda s: pd.DataFrame())
    report = evaluate_go_live(events, Settings(mode="paper"), eval_report)
    assert report.ready is False
    assert _check(report, "shadow_gate_promote").passed is False
    assert _check(report, "paper_ai_closed_60").passed is False
    assert _check(report, "paper_duration_90_days").passed is False
    # Safety state itself is correct: switches are off, as they must be pre-gate.
    assert _check(report, "live_switches_still_off").passed is True


def test_drawdown_failure_blocks_readiness():
    events = []
    for i in range(59):
        events.extend(_ai_trade(day=2 * i, pnl=10.0, idx=i))
    events.extend(_ai_trade(day=118, pnl=-20000.0, idx=59))
    report = evaluate_go_live(events, Settings(mode="paper"), _promote_eval_report())
    assert _check(report, "paper_drawdown_under_10pct").passed is False
    assert report.paper_max_drawdown_pct > 10.0
    assert report.ready is False


def test_protection_violation_blocks_readiness():
    events = _ready_events() + [_ev(119, "stop_unprotected", "AAPL", {"qty": 10.0})]
    report = evaluate_go_live(events, Settings(mode="paper"), _promote_eval_report())
    assert _check(report, "zero_protection_violations").passed is False
    assert report.ready is False


def test_live_switches_already_set_means_not_ready(monkeypatch):
    monkeypatch.setenv("ALPACA_LIVE_CONFIRM", "I_UNDERSTAND")
    report = evaluate_go_live(_ready_events(), Settings(mode="live"), _promote_eval_report())
    assert _check(report, "live_switches_still_off").passed is False
    assert report.ready is False


def test_report_markdown():
    report = evaluate_go_live(_ready_events(), Settings(mode="paper"), _promote_eval_report())
    text = build_golive_report(report)
    assert "**READY**" in text
    assert "10% of intended capital" in text
    assert "changes nothing" in text


def test_cli_golive_check(tmp_path, monkeypatch, capsys):
    journal = Journal(tmp_path / "j.sqlite")
    journal.record("heartbeat", "-", {}, "test")
    journal.close()
    monkeypatch.setenv("JOURNAL_PATH", str(tmp_path / "j.sqlite"))
    cfg = tmp_path / "settings.yaml"
    cfg.write_text("mode: paper\n", encoding="utf-8")

    import trades_ai.runner.main as main_module

    class _FakeMarket:
        def __init__(self, settings=None):
            pass

        def bars(self, symbol, lookback_days=120):
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])

    monkeypatch.setattr(main_module, "MarketData", _FakeMarket)
    rc = main_module.main(["go-live-check", "--config", str(cfg)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "NOT READY" in out
    assert "shadow_gate_promote" in out

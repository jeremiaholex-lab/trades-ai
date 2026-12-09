"""Phase 7 weekly review: deterministic findings/proposals, AI draft grounding,
eval parameter plumbing, CLI wiring. Proposals must never auto-apply."""

from datetime import timedelta
from pathlib import Path

import pandas as pd
import pytest

from trades_ai.ai.eval import (
    CALIBRATION_BANDS,
    EvalReport,
    HypotheticalOutcome,
    evaluate_decisions,
    gate_verdict,
    metrics_for_outcomes,
)
from trades_ai.ai.review import build_weekly_review
from trades_ai.config import Settings
from trades_ai.journal.trade_log import Event, Journal

BASELINE_STOCK_EXP = 0.206


def _outcome(symbol="SPY", pnl=50.0, r=0.2, confidence=0.8, parameter_set=None, exit_day=5):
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
        parameter_set=parameter_set,
    )


def _make_report(outcomes=(), decisions_total=0, accepted=0, rejected=0, enters=0,
                 no_trades=0, span=0.0, baseline=None):
    baseline = baseline if baseline is not None else {"stock": BASELINE_STOCK_EXP, "crypto": 0.312}
    closed_by_class = {"stock": [], "crypto": []}
    for o in outcomes:
        if o.status == "closed":
            closed_by_class["crypto" if "/" in o.symbol else "stock"].append(o)
    metrics = {c: metrics_for_outcomes(outs, 100000.0) for c, outs in closed_by_class.items()}
    calibration = {
        f"{lo:.1f}-{min(hi, 1.0):.1f}": [o for outs in closed_by_class.values() for o in outs if lo <= o.confidence < hi]
        for lo, hi in CALIBRATION_BANDS
    }
    verdict, checks = gate_verdict(closed_by_class, metrics, span, calibration, baseline)
    return EvalReport(
        generated_at="2026-01-08T00:00:00+00:00",
        decisions_total=decisions_total,
        accepted_decisions=accepted,
        rejected_decisions=rejected,
        accepted_enters=enters,
        model_no_trades=no_trades,
        model_exits=0,
        model_holds=0,
        outcomes=tuple(outcomes),
        metrics_by_class=metrics,
        calibration=calibration,
        baseline_orders=0,
        agreement_count=0,
        agreement_rate=None,
        observation_span_days=span,
        gate_checks=checks,
        verdict=verdict,
        baseline_expectancy_by_class=baseline,
    )


def _ev(payload, ts="2026-01-01T00:00:00+00:00", symbol="-"):
    return Event(id=0, ts=ts, kind="ai_decision", symbol=symbol, payload=payload, reason="")


class StubClient:
    def __init__(self, reply=None, exc=None):
        self.reply = reply
        self.exc = exc

    def complete(self, system, user):
        if self.exc is not None:
            raise self.exc
        return self.reply


def test_gate_progress_and_continue_proposal_when_insufficient():
    report = _make_report(decisions_total=3, accepted=1, rejected=2, no_trades=1, span=0.1)
    events = [_ev({"accepted": True, "action": "NO_TRADE"})] + [
        _ev({"accepted": False, "action": "NO_TRADE", "rejection_reason": "llm_unavailable:http_503"})
    ] * 2
    review = build_weekly_review(events, report)
    assert any(f.title.startswith("Gate progress") for f in review.findings)
    assert any(p.kind == "config" and "Continue shadow" in p.title for p in review.proposals)
    assert "## Proposals (human approval required" in review.markdown
    assert "never auto-applied" in review.markdown
    assert review.ai_draft_status == "skipped"


def test_rejection_storm_blocker_and_model_proposal():
    events = (
        [_ev({"accepted": False, "action": "NO_TRADE", "rejection_reason": "llm_unavailable:http_503"})] * 15
        + [_ev({"accepted": False, "action": "NO_TRADE", "rejection_reason": "grounding:ungrounded_number"})] * 3
        + [_ev({"accepted": True, "action": "NO_TRADE"})] * 2
    )
    report = _make_report(decisions_total=20, accepted=2, rejected=18, no_trades=2, span=1.0)
    review = build_weekly_review(events, report)
    blockers = [f for f in review.findings if f.severity == "blocker"]
    assert blockers and "rejected" in blockers[0].title.lower()
    assert any(p.kind == "model" for p in review.proposals)
    assert "llm_unavailable x15" in review.markdown


def test_calibration_inversion_finding_and_prompt_proposal():
    outcomes = (
        [_outcome(r=0.3, pnl=75.0, confidence=0.55, exit_day=(i % 27) + 2) for i in range(12)]
        + [_outcome(r=-0.1, pnl=-25.0, confidence=0.85, exit_day=(i % 27) + 2) for i in range(12)]
    )
    report = _make_report(outcomes, decisions_total=24, accepted=24, enters=24, span=40.0)
    review = build_weekly_review([], report)
    assert any("Confidence is not informative" in f.title for f in review.findings)
    assert any(p.kind == "prompt" for p in review.proposals)


def test_class_underperformance_finding_requires_backtest():
    outcomes = [_outcome(r=0.05, pnl=12.5, confidence=0.85, exit_day=(i % 27) + 2) for i in range(20)]
    report = _make_report(outcomes, decisions_total=20, accepted=20, enters=20, span=40.0)
    review = build_weekly_review([], report)
    assert any("stock expectancy" in f.title for f in review.findings)
    param_proposals = [p for p in review.proposals if p.kind == "parameter"]
    assert param_proposals and all(p.requires_backtest for p in param_proposals)


def test_parameter_concentration_finding():
    events = [
        _ev({"accepted": True, "action": "ENTER", "symbol": "SPY", "strategy": "breakout",
             "parameter_set": "lookback55_atr2.5"}, symbol="SPY")
        for _ in range(12)
    ]
    outcomes = [
        _outcome(r=0.2, pnl=50.0, confidence=0.85, parameter_set="lookback55_atr2.5", exit_day=(i % 27) + 2)
        for i in range(12)
    ]
    report = _make_report(outcomes, decisions_total=12, accepted=12, enters=12, span=40.0)
    review = build_weekly_review(events, report)
    assert any("concentrated" in f.title.lower() for f in review.findings)
    assert any(p.kind == "parameter" for p in review.proposals)
    assert "lookback55_atr2.5: 12" in review.markdown


def test_ai_draft_accepted_when_grounded():
    report = _make_report(decisions_total=3, accepted=1, rejected=2, no_trades=1)
    draft = "Shadow sample remains small with 3 decisions and no scored entries yet this week."
    review = build_weekly_review([], report, client=StubClient(reply=draft))
    assert review.ai_draft_status == "ok"
    assert review.ai_draft == draft
    assert "AI draft summary (untrusted narrative" in review.markdown


def test_ai_draft_rejected_when_ungrounded():
    report = _make_report(decisions_total=3, accepted=1, rejected=2, no_trades=1)
    review = build_weekly_review([], report, client=StubClient(reply="Expectancy reached 999.99R this week overall."))
    assert review.ai_draft is None
    assert review.ai_draft_status.startswith("rejected")
    assert "999.99" not in review.markdown


def test_ai_draft_unavailable_on_client_error():
    report = _make_report(decisions_total=1, accepted=1, no_trades=1)
    review = build_weekly_review([], report, client=StubClient(exc=RuntimeError("down")))
    assert review.ai_draft is None
    assert review.ai_draft_status == "unavailable:RuntimeError"
    assert "deterministic report above stands" in review.markdown


# --- eval plumbing for parameter_set ------------------------------------------

def _segment_bars():
    closes = (
        [100.0] * 30
        + [100 + (i + 1) * (25 / 15) for i in range(15)]
        + [125 + (i + 1) * 1.0 for i in range(10)]
        + [135 - (i + 1) * (40 / 35) for i in range(35)]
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


def test_evaluate_applies_selected_parameter_set():
    from trades_ai.tools.parameter_grid import load_parameter_grid

    bars = _segment_bars()
    ts = str(bars.index[43] + timedelta(hours=12))
    grid_path = Path(__file__).resolve().parents[1] / "PARAMETER_GRID.md"
    param_cards = load_parameter_grid(grid_path)
    event = _ev(
        {"action": "ENTER", "symbol": "AAPL", "strategy": "breakout",
         "parameter_set": "lookback55_atr2.5", "confidence": 0.72, "accepted": True},
        ts=ts, symbol="AAPL",
    )
    report = evaluate_decisions(
        [event], Settings(), bars_provider=lambda s: bars, parameter_cards=param_cards,
    )
    assert report.outcomes[0].status == "closed"
    assert report.outcomes[0].parameter_set == "lookback55_atr2.5"

    bad = _ev(
        {"action": "ENTER", "symbol": "AAPL", "strategy": "breakout",
         "parameter_set": "lookback99_atr9", "confidence": 0.72, "accepted": True},
        ts=ts, symbol="AAPL",
    )
    report2 = evaluate_decisions(
        [bad], Settings(), bars_provider=lambda s: bars, parameter_cards=param_cards,
    )
    assert report2.outcomes[0].status == "invalid"


# --- CLI ----------------------------------------------------------------------

def test_cli_ai_review_no_ai(tmp_path, monkeypatch, capsys):
    journal = Journal(tmp_path / "j.sqlite")
    journal.record("ai_decision", "SPY", {"action": "NO_TRADE", "symbol": None, "strategy": None,
                                          "confidence": 0.5, "thesis": "", "evidence": [],
                                          "accepted": True}, "test decision")
    journal.close()
    monkeypatch.setenv("JOURNAL_PATH", str(tmp_path / "j.sqlite"))
    cfg = tmp_path / "settings.yaml"
    cfg.write_text("mode: paper\n", encoding="utf-8")
    out_path = tmp_path / "review.md"

    import trades_ai.runner.main as main_module

    class _FakeMarket:
        def __init__(self, settings=None):
            pass

        def bars(self, symbol, lookback_days=120):
            return _segment_bars()

    monkeypatch.setattr(main_module, "MarketData", _FakeMarket)
    rc = main_module.main(["ai-review", "--config", str(cfg), "--no-ai", "--out", str(out_path)])
    printed = capsys.readouterr().out
    assert rc == 0
    assert "weekly review written" in printed
    text = out_path.read_text(encoding="utf-8")
    assert "Weekly AI review" in text
    assert "human approval" in text
    assert "INSUFFICIENT_DATA" in text

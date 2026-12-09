"""Phase 8 go-live readiness checker: every gate, measured from the journal.

This module deliberately does NOT flip anything to live. It evaluates the
GO-LIVE checklist against recorded evidence (shadow ai-eval verdict, AI
paper fills joined to their AI entry orders, journal span, protection
events, and the current live-switch state) and prints PASS/FAIL per item.
Live capital (funding 10%, setting mode=live + live keys + the hand-set
ALPACA_LIVE_CONFIRM env token) remains a separate human action taken only
when every check passes - mirroring GO-LIVE.md: "two deliberate steps, and
both of them are yours, not the bot's".
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import pandas as pd

from trades_ai.ai.eval import GATE_MIN_CLOSED_TRADES as SHADOW_MIN_CLOSED
from trades_ai.ai.eval import GATE_MIN_OBSERVATION_DAYS as SHADOW_MIN_DAYS
from trades_ai.ai.eval import EvalReport

PAPER_MIN_CLOSED_TRADES = 60
PAPER_MIN_DAYS = 90
MAX_DRAWDOWN_LIMIT_PCT = 10.0


@dataclass(frozen=True)
class GateCheck:
    name: str
    passed: bool
    evidence: str


@dataclass(frozen=True)
class GoLiveReport:
    generated_at: str
    checks: tuple[GateCheck, ...]
    ready: bool
    paper_ai_closed: int
    paper_expectancy_r: float | None
    paper_max_drawdown_pct: float | None
    journal_span_days: float


def _parse_ts(value) -> pd.Timestamp | None:
    try:
        ts = pd.Timestamp(value)
    except (ValueError, TypeError):
        return None
    if ts is None or pd.isna(ts):
        return None
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    return ts


def ai_paper_fills(events) -> list[dict]:
    """Closed AI paper trades: order_filled events joined by client_order_id
    to their source=ai order_submitted entries. R reconstructed from the
    journaled entry price/stop (risk per share)."""
    submitted: dict[str, dict] = {}
    for e in events or []:
        if getattr(e, "kind", None) != "order_submitted":
            continue
        payload = getattr(e, "payload", None) or {}
        if payload.get("source") != "ai" or payload.get("exit") or payload.get("dry_run"):
            continue
        coid = payload.get("client_order_id")
        if coid:
            submitted.setdefault(str(coid), payload)

    fills = []
    for e in events or []:
        if getattr(e, "kind", None) != "order_filled":
            continue
        payload = getattr(e, "payload", None) or {}
        entry_order = submitted.get(str(payload.get("client_order_id") or ""))
        if entry_order is None or payload.get("pnl") is None:
            continue
        try:
            pnl = float(payload["pnl"])
        except (TypeError, ValueError):
            continue
        r_multiple = None
        try:
            qty = float(payload.get("qty") or entry_order.get("qty") or 0.0)
            entry_price = float(payload.get("entry") or entry_order.get("price"))
            exit_price = float(payload.get("exit"))
            risk_per_share = float(entry_order.get("price")) - float(entry_order.get("stop_price"))
            if qty > 0 and risk_per_share > 0:
                # (exit - entry) is already per-share; pnl = that * qty.
                r_multiple = (exit_price - entry_price) / risk_per_share
        except (TypeError, ValueError):
            r_multiple = None
        fills.append({
            "ts": str(getattr(e, "ts", "")),
            "symbol": str(getattr(e, "symbol", "")),
            "pnl": pnl,
            "r_multiple": r_multiple,
        })
    fills.sort(key=lambda f: f["ts"])
    return fills


def _max_drawdown_pct(fills: list[dict], start_equity: float) -> float:
    equity = float(start_equity)
    peak = equity
    max_dd = 0.0
    for f in fills:
        equity += float(f["pnl"])
        peak = max(peak, equity)
        if peak > 0:
            max_dd = max(max_dd, (peak - equity) / peak * 100.0)
    return max_dd


def evaluate_go_live(events, settings, eval_report: EvalReport) -> GoLiveReport:
    """All GO-LIVE gates from journal + shadow evidence. Pure: reads only."""
    events = list(events or [])
    timestamps = [t for t in (_parse_ts(getattr(e, "ts", None)) for e in events) if t is not None]
    span_days = float((max(timestamps) - min(timestamps)).total_seconds() / 86400.0) if len(timestamps) >= 2 else 0.0

    fills = ai_paper_fills(events)
    rs = [f["r_multiple"] for f in fills if f["r_multiple"] is not None]
    expectancy_r = (sum(rs) / len(rs)) if rs else None
    drawdown = _max_drawdown_pct(fills, float(settings.equity)) if fills else None

    shadow_closed = sum(1 for o in eval_report.outcomes if o.status == "closed")
    protection_violations = sum(1 for e in events if getattr(e, "kind", None) == "stop_unprotected")
    live_confirm_set = os.environ.get("ALPACA_LIVE_CONFIRM") == "I_UNDERSTAND"
    live_switches_off = settings.mode != "live" and not live_confirm_set

    checks = (
        GateCheck(
            "shadow_gate_promote",
            eval_report.verdict == "PROMOTE_CANDIDATE",
            f"ai-eval verdict={eval_report.verdict}",
        ),
        GateCheck(
            "shadow_sample_60_trades_28_days",
            shadow_closed >= SHADOW_MIN_CLOSED and eval_report.observation_span_days >= SHADOW_MIN_DAYS,
            f"{shadow_closed} closed hypothetical trades, {eval_report.observation_span_days:.1f} observation days",
        ),
        GateCheck(
            "paper_duration_90_days",
            span_days >= PAPER_MIN_DAYS,
            f"journal span {span_days:.1f} days (same-config paper period)",
        ),
        GateCheck(
            "paper_ai_closed_60",
            len(fills) >= PAPER_MIN_CLOSED_TRADES,
            f"{len(fills)} closed AI paper trades (fills joined to source=ai entries)",
        ),
        GateCheck(
            "paper_expectancy_positive",
            expectancy_r is not None and expectancy_r > 0,
            f"expectancy_R={expectancy_r:+.3f} over {len(rs)} fills with R"
            if expectancy_r is not None else "no AI fills with reconstructable R yet",
        ),
        GateCheck(
            "paper_drawdown_under_10pct",
            drawdown is not None and drawdown < MAX_DRAWDOWN_LIMIT_PCT,
            f"max drawdown {drawdown:.1f}% from journaled AI fills at settings equity"
            if drawdown is not None else "no AI fills yet",
        ),
        GateCheck(
            "zero_protection_violations",
            protection_violations == 0,
            f"stop_unprotected events={protection_violations} (proxy for unprotected-position violations)",
        ),
        GateCheck(
            "live_switches_still_off",
            live_switches_off,
            f"settings.mode={settings.mode}, ALPACA_LIVE_CONFIRM {'set' if live_confirm_set else 'not set'}",
        ),
    )
    return GoLiveReport(
        generated_at=eval_report.generated_at,
        checks=checks,
        ready=all(c.passed for c in checks),
        paper_ai_closed=len(fills),
        paper_expectancy_r=expectancy_r,
        paper_max_drawdown_pct=drawdown,
        journal_span_days=span_days,
    )


def build_golive_report(report: GoLiveReport) -> str:
    lines = [
        "# Go-live readiness check (Phase 8 gate)",
        "",
        f"Generated: {report.generated_at}",
        "",
        f"**{'READY' if report.ready else 'NOT READY'}**",
        "",
        "Every check must pass before any live-capital step (funding 10%, mode=live, live keys).",
        "This checker changes nothing.",
        "",
    ]
    for check in report.checks:
        lines.append(f"- [{'x' if check.passed else ' '}] **{check.name}** — {check.evidence}")
    lines += [
        "",
        "## Paper numbers measured from the journal",
        "",
        f"- Closed AI paper trades: {report.paper_ai_closed}",
        f"- Expectancy (R): {report.paper_expectancy_r:+.3f}" if report.paper_expectancy_r is not None else "- Expectancy (R): n/a",
        f"- Max drawdown: {report.paper_max_drawdown_pct:.1f}%" if report.paper_max_drawdown_pct is not None else "- Max drawdown: n/a",
        f"- Journal span: {report.journal_span_days:.1f} days",
        "",
        "## Only when READY (human steps, in order)",
        "",
        "1. Fund the live account with 10% of intended capital (not all of it).",
        "2. config/settings.yaml: mode: live. 3. Live keys into .env (not paper keys).",
        "4. Set in your shell only: $env:ALPACA_LIVE_CONFIRM = \"I_UNDERSTAND\"",
        "5. Run 3 months at that size; scale only if live expectancy stays positive",
        "   and drawdown stays under 10%. Kill switch: stop the process.",
        "",
    ]
    return "\n".join(lines)

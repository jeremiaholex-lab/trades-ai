"""Weekly offline review loop (Phase 7): deterministic findings + proposals,
with an optional numbers-checked AI draft summary. Nothing here applies
anything: proposals require backtest evidence where flagged, explicit human
approval, and a normal reviewed commit. There is no online learning and no
code path from a review report to a config/prompt change.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone

from trades_ai.ai.eval import GATE_MIN_CLOSED_TRADES, GATE_MIN_OBSERVATION_DAYS, EvalReport, gate_verdict

SEVERITY_INFO = "info"
SEVERITY_WARN = "warn"
SEVERITY_BLOCKER = "blocker"

_NUMBER_RE = re.compile(r"\$?\s*(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d+)")

REVIEW_SYSTEM_PROMPT = (
    "You draft a short weekly review summary for a paper-trading bot from the "
    "deterministic metrics report provided. Use ONLY numbers that appear in the "
    "report. Do not recommend live trading, mode changes, or any config change "
    "beyond what the report's findings already say. Write at most 180 words of "
    "plain paragraphs, then exactly three bullet takeaways."
)


@dataclass(frozen=True)
class Finding:
    severity: str  # info | warn | blocker
    title: str
    evidence: str
    action: str


@dataclass(frozen=True)
class Proposal:
    pid: str
    kind: str  # config | prompt | parameter | model
    title: str
    rationale: str
    requires_backtest: bool


@dataclass(frozen=True)
class WeeklyReview:
    generated_at: str
    findings: tuple[Finding, ...]
    proposals: tuple[Proposal, ...]
    ai_draft: str | None
    ai_draft_status: str  # ok | skipped | unavailable:<type> | rejected:<reason>
    markdown: str


def _numbers_in(text: str) -> list[float]:
    out = []
    for match in _NUMBER_RE.finditer(text or ""):
        try:
            out.append(float(match.group(1).replace(",", "")))
        except ValueError:
            continue
    return out


def _grounded_numbers(text: str, allowed: list[float]) -> bool:
    return all(
        any(abs(n - a) <= max(0.01, 0.01 * abs(a)) for a in allowed)
        for n in _numbers_in(text)
    )


def _rejection_prefixes(events) -> Counter:
    counts: Counter = Counter()
    for e in events or []:
        if getattr(e, "kind", None) != "ai_decision":
            continue
        payload = getattr(e, "payload", None) or {}
        if payload.get("accepted"):
            continue
        reason = str(payload.get("rejection_reason") or "unknown")
        counts[reason.split(":")[0]] += 1
    return counts


def _parameter_usage(events) -> Counter:
    counts: Counter = Counter()
    for e in events or []:
        if getattr(e, "kind", None) != "ai_decision":
            continue
        payload = getattr(e, "payload", None) or {}
        if payload.get("accepted") and payload.get("action") == "ENTER":
            counts[str(payload.get("parameter_set") or "default/unspecified")] += 1
    return counts


def _deterministic_findings(events, report: EvalReport) -> tuple[list[Finding], list[Proposal]]:
    findings: list[Finding] = []
    proposals: list[Proposal] = []

    def propose(kind, title, rationale, requires_backtest=False):
        proposals.append(Proposal(
            pid=f"P{len(proposals) + 1}", kind=kind, title=title,
            rationale=rationale, requires_backtest=requires_backtest,
        ))

    total_closed = sum(m.trades for m in report.metrics_by_class.values())
    findings.append(Finding(
        severity=SEVERITY_INFO,
        title=f"Gate progress: {report.verdict}",
        evidence=(
            f"{total_closed}/{GATE_MIN_CLOSED_TRADES} closed hypothetical trades, "
            f"{report.observation_span_days:.1f}/{GATE_MIN_OBSERVATION_DAYS} observation days"
        ),
        action="Continue shadow observation until both samples are met; promotion also requires beats-baseline and calibration checks.",
    ))

    decisions = report.decisions_total
    rejected = report.rejected_decisions
    if decisions >= 10 and rejected / max(decisions, 1) > 0.5:
        top = ", ".join(f"{k} x{v}" for k, v in _rejection_prefixes(events).most_common(3)) or "unknown"
        findings.append(Finding(
            severity=SEVERITY_BLOCKER,
            title="High rejected-decision rate",
            evidence=f"{rejected}/{decisions} AI decisions rejected ({top})",
            action="Check provider/model health and validation logs before trusting this shadow sample; do not promote on rejected-heavy data.",
        ))
        propose(
            "model",
            "Review LLM provider/model reliability and retry settings",
            "Rejected-heavy samples waste observation time and bias the gate; fix the cause, then restart/extend the observation window.",
            requires_backtest=False,
        )

    low = [o for outs in report.calibration.values() for o in outs if o.confidence < 0.7]
    high = [o for outs in report.calibration.values() for o in outs if o.confidence >= 0.7]
    if len(low) >= 10 and len(high) >= 10:
        mean_low = sum(float(o.r_multiple or 0.0) for o in low) / len(low)
        mean_high = sum(float(o.r_multiple or 0.0) for o in high) / len(high)
        if mean_high <= mean_low:
            findings.append(Finding(
                severity=SEVERITY_WARN,
                title="Confidence is not informative",
                evidence=f"high-confidence expectancy {mean_high:+.3f}R <= low-confidence {mean_low:+.3f}R (n={len(high)}/{len(low)})",
                action="Treat model confidence as uncalibrated: draft a prompt revision for human review, then re-observe in shadow before any promotion.",
            ))
            propose(
                "prompt",
                "Draft prompt revision for confidence calibration (human review required)",
                "Confidence bands currently do not rank outcomes; any prompt change needs a fresh shadow observation window afterwards.",
                requires_backtest=False,
            )

    baseline = report.baseline_expectancy_by_class or {}
    for cls in ("stock", "crypto"):
        metrics = report.metrics_by_class.get(cls)
        base_exp = baseline.get(cls)
        if metrics is not None and metrics.trades >= 15 and base_exp is not None and metrics.expectancy_r <= base_exp:
            findings.append(Finding(
                severity=SEVERITY_WARN,
                title=f"{cls} expectancy at or below baseline blend",
                evidence=f"{cls} expectancy {metrics.expectancy_r:+.3f}R vs baseline {base_exp:+.3f}R over {metrics.trades} closed trades",
                action=f"Do not widen {cls} selection until the gap is explained by fresh backtests.",
            ))
            propose(
                "parameter",
                f"Re-run parameter grid backtests for {cls} symbols before selection changes",
                "Forward shadow expectancy trails the backtested baseline blend; parameter changes without new backtest evidence would be guesswork.",
                requires_backtest=True,
            )

    usage = _parameter_usage(events)
    total_enters = sum(usage.values())
    if total_enters >= 10:
        top_label, top_count = usage.most_common(1)[0]
        if top_label != "default/unspecified" and top_count / total_enters > 0.7:
            findings.append(Finding(
                severity=SEVERITY_WARN,
                title="Parameter selection is concentrated",
                evidence=f"{top_label} chosen in {top_count}/{total_enters} accepted ENTERs",
                action="Evidence-check this set's regime segments (small-n) before relying on it; consider requiring segment support in the prompt.",
            ))
            propose(
                "parameter",
                "Evidence-check the concentrated parameter set before widening its use",
                "Concentration on one set (often a small-n segment winner) is an overfitting risk until forward outcomes confirm it.",
                requires_backtest=True,
            )

    if not proposals:
        if report.verdict == "PROMOTE_CANDIDATE":
            propose(
                "config",
                "Human promotion review: consider ai.mode=paper for the Phase 5 gate",
                "All ai-eval checks pass on shadow data; paper execution still requires the full GO-LIVE observation (60+ executed trades).",
                requires_backtest=False,
            )
        else:
            propose(
                "config",
                "Continue shadow observation; no mode change",
                "Gate sample is incomplete and no deterministic blocker was found this period.",
                requires_backtest=False,
            )
    return findings, proposals


def _fmt(value, digits: int = 3) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return "n/a"


def _render_core(events, report: EvalReport, journal_stats, findings, proposals) -> str:
    lines = [
        "# Weekly AI review (Phase 7 — offline, nothing auto-applied)",
        "",
        f"Generated: {report.generated_at}",
        "",
        "## Gate progress",
        "",
        f"**Verdict: {report.verdict}**",
        "",
    ]
    for check, passed in report.gate_checks.items():
        lines.append(f"- [{'x' if passed else ' '}] {check}")
    lines += ["", "## Decisions", ""]
    lines.append(
        f"- Journaled: {report.decisions_total} (accepted {report.accepted_decisions}, rejected {report.rejected_decisions})"
    )
    lines.append(f"- Accepted by action: ENTER {report.accepted_enters}, NO_TRADE {report.model_no_trades}, EXIT {report.model_exits}, HOLD {report.model_holds}")
    prefixes = _rejection_prefixes(events)
    if prefixes:
        lines.append("- Rejection reasons: " + ", ".join(f"{k} x{v}" for k, v in prefixes.most_common()))
    lines += ["", "## Shadow performance by asset class (never pooled)", ""]
    for cls, title in (("stock", "Stocks"), ("crypto", "Crypto")):
        m = report.metrics_by_class.get(cls)
        base_exp = report.baseline_expectancy_by_class.get(cls)
        lines.append(f"### {title}")
        lines.append("")
        if base_exp is not None:
            lines.append(f"- Baseline blended expectancy (backtest cards): {_fmt(base_exp)}R")
        if m is None or m.trades == 0:
            lines.append("- No closed hypothetical trades yet.")
        else:
            lines.append(
                f"- Closed: {m.trades} | win rate {_fmt(m.win_rate * 100, 1)}% | expectancy {_fmt(m.expectancy_r)}R | "
                f"PF {_fmt(m.profit_factor)} | max DD {_fmt(m.max_drawdown_pct, 1)}% | return {_fmt(m.total_return_pct, 1)}%"
            )
        lines.append("")

    usage = _parameter_usage(events)
    lines += ["## Parameter selection usage (accepted ENTERs)", ""]
    if usage:
        for label, count in usage.most_common():
            lines.append(f"- {label}: {count}")
    else:
        lines.append("- No accepted ENTERs yet.")
    by_param: dict[str, list] = {}
    for o in report.outcomes:
        if o.status == "closed":
            by_param.setdefault(o.parameter_set or "default/unspecified", []).append(o)
    if by_param:
        lines.append("")
        lines.append("Closed hypothetical expectancy by parameter set:")
        for label in sorted(by_param):
            outs = by_param[label]
            mean_r = sum(float(o.r_multiple or 0.0) for o in outs) / len(outs)
            lines.append(f"- {label}: trades={len(outs)} expectancy={_fmt(mean_r)}R")
    lines.append("")

    lines += ["## Calibration (closed ENTERs)", "", "| Band | Trades | Win rate | Expectancy (R) |", "|---|---|---|---|"]
    for label, outs in report.calibration.items():
        if outs:
            rs = [float(o.r_multiple or 0.0) for o in outs]
            lines.append(f"| {label} | {len(outs)} | {_fmt(sum(1 for r in rs if r > 0) / len(rs) * 100, 1)}% | {_fmt(sum(rs) / len(rs))} |")
        else:
            lines.append(f"| {label} | 0 | n/a | n/a |")
    lines.append("")

    lines += ["## Journal track record (executed fills)", ""]
    if journal_stats is None:
        lines.append("- n/a")
    else:
        o = journal_stats.overall
        lines.append(
            f"- Overall fills: trades={o.trades} win_rate={_fmt(o.win_rate * 100, 1)}% "
            f"avg_pnl={_fmt(o.avg_pnl, 2)} profit_factor={_fmt(o.profit_factor)}"
        )
    lines += ["", "## Findings (deterministic)", ""]
    for f in findings:
        lines.append(f"- [{f.severity}] **{f.title}** — {f.evidence}")
        lines.append(f"  Action: {f.action}")
    lines += ["", "## Proposals (human approval required — never auto-applied)", ""]
    for p in proposals:
        lines.append(
            f"- [ ] {p.pid} [{p.kind}] {p.title} — {p.rationale} "
            f"(backtest evidence required: {'yes' if p.requires_backtest else 'no'})"
        )
    lines.append("")
    lines.append("Approval rule: a proposal is applied only via an explicit human decision and a normal reviewed commit (with tests). This report changes no config, prompt, or code.")
    lines.append("")
    return "\n".join(lines)


def _draft_summary(client, core_markdown: str) -> tuple[str | None, str]:
    try:
        text = client.complete(REVIEW_SYSTEM_PROMPT, core_markdown)
    except Exception as exc:
        return None, f"unavailable:{type(exc).__name__}"
    if not isinstance(text, str) or not text.strip():
        return None, "rejected:empty"
    allowed = _numbers_in(core_markdown)
    if not _grounded_numbers(text, allowed):
        return None, "rejected:ungrounded_number"
    return text.strip()[:2000], "ok"


def build_weekly_review(events, eval_report: EvalReport, journal_stats=None,
                        client=None, generated_at: str | None = None) -> WeeklyReview:
    """Deterministic review + optional numbers-checked AI draft.

    The draft can never alter findings, proposals, or the verdict; it is
    appended as a labeled narrative section only after grounding checks.
    """
    findings, proposals = _deterministic_findings(events, eval_report)
    core = _render_core(events, eval_report, journal_stats, findings, proposals)

    if client is None:
        draft, draft_status = None, "skipped"
    else:
        draft, draft_status = _draft_summary(client, core)

    markdown = core
    if draft:
        markdown += "## AI draft summary (untrusted narrative — numbers-checked only)\n\n" + draft + "\n"
    else:
        markdown += (
            "## AI draft summary\n\n"
            f"- unavailable ({draft_status}); the deterministic report above stands on its own.\n"
        )

    return WeeklyReview(
        generated_at=generated_at or eval_report.generated_at or datetime.now(timezone.utc).isoformat(),
        findings=tuple(findings),
        proposals=tuple(proposals),
        ai_draft=draft,
        ai_draft_status=draft_status,
        markdown=markdown,
    )

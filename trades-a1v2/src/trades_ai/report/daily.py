"""Daily markdown report: what the bot did, why, and what it refused to do."""

from __future__ import annotations

from datetime import date as date_cls
from pathlib import Path

from trades_ai.advisor.llm import summarize_events
from trades_ai.journal.trade_log import Journal


def _f(value) -> str:
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return "n/a"


def build_daily_report(
    journal: Journal, broker, date: str, broker_error: str | None = None
) -> str:
    lines: list[str] = [f"# Trading report {date}", ""]

    # Only this day's activity: an "all time" report misleads you about yesterday.
    events = journal.events(on_date=date)

    if broker_error is not None:
        lines += [
            "> **BROKER UNREACHABLE** - equity and open positions are unknown.",
            f"> {broker_error}",
            "> Do not read this report as a statement of your account value.",
            "",
        ]

    lines += ["## Summary", ""]
    if broker_error is None:
        lines.append(f"- Equity: {_f(broker.account_equity())}")
    else:
        lines.append("- Equity: unknown (broker unreachable)")
    submitted = [e for e in events if e.kind == "order_submitted"]
    filled = [e for e in events if e.kind == "order_filled"]
    pnl = sum(float(e.payload.get("pnl", 0) or 0) for e in filled)
    lines.append(f"- Trades opened: {len(submitted)}")
    lines.append(f"- Trades closed: {len(filled)}")
    lines.append(f"- Realized P&L: {_f(pnl)}")
    unproa = [e for e in events if e.kind == "stop_unprotected"]
    if unproa:
        lines.append(f"- **WARNING: {len(unproa)} position(s) found without a stop**")
    lines.append("")

    lines += ["## Trades", ""]
    if not filled:
        lines.append("No trades closed today.")
    else:
        lines += ["| Symbol | Qty | Entry | Exit | P&L | Note |", "|---|---|---|---|---|---|"]
        for e in filled:
            p = e.payload
            note = e.reason
            if p.get("estimated"):
                note += " (exit price estimated from the last bar)"
            lines.append(
                f"| {e.symbol} | {p.get('qty', '')} | {_f(p.get('entry'))} | "
                f"{_f(p.get('exit'))} | {_f(p.get('pnl'))} | {note} |"
            )
    lines.append("")

    lines += ["## Open positions", ""]
    if broker_error is not None:
        lines.append("Unknown: broker unreachable.")
    else:
        try:
            positions = broker.positions()
        except Exception as exc:  # never invent a flat book
            lines.append(f"Unknown: could not read positions ({type(exc).__name__}: {exc}).")
            positions = None
        if positions == []:
            lines.append("Flat.")
        elif positions:
            lines += ["| Symbol | Qty | Avg entry | Market value |", "|---|---|---|---|"]
            for pos in positions:
                lines.append(
                    f"| {pos.symbol} | {pos.qty} | {_f(pos.avg_entry_price)} | {_f(pos.market_value)} |"
                )
    lines.append("")

    # AI shadow decisions: observational in Phase 3 (nothing executed from these).
    ai_events = [e for e in events if e.kind == "ai_decision"]
    lines += ["## AI shadow decisions", ""]
    if not ai_events:
        lines.append("No AI decisions today (ai.mode may be off).")
    else:
        ai_accepted = sum(1 for e in ai_events if e.payload.get("accepted"))
        lines.append(f"- Decisions: {len(ai_events)} (accepted {ai_accepted}, rejected {len(ai_events) - ai_accepted})")
        lines.append("")
        lines += ["| Symbol | Action | Strategy | Confidence | Note |", "|---|---|---|---|---|"]
        for e in ai_events:
            p = e.payload
            note = (p.get("thesis") or p.get("rejection_reason") or "")
            note = note.replace("|", "/")
            if len(note) > 120:
                note = note[:117] + "..."
            lines.append(
                f"| {e.symbol} | {p.get('action', '')} | {p.get('strategy') or '-'} | "
                f"{_f(p.get('confidence'))} | {note} |"
            )
    lines.append("")

    lines += ["## Vetoes", ""]
    vetoes = [e for e in events if e.kind in ("veto", "risk_reject")]
    if not vetoes:
        lines.append("Nothing vetoed.")
    else:
        for e in vetoes:
            lines.append(f"- {e.symbol}: {e.reason}")
    lines.append("")

    lines += ["## Unprotected positions", ""]
    if broker_error is not None:
        lines.append("Unknown: broker unreachable.")
    elif not unproa:
        lines.append("None: every position had a working stop.")
    else:
        for e in unproa:
            lines.append(f"- {e.symbol}: {e.reason} ({e.ts})")
    lines.append("")

    lines += ["## Errors", ""]
    errors = [e for e in events if e.kind in ("error", "order_failed")]
    if not errors:
        lines.append("No errors.")
    else:
        for e in errors:
            lines.append(f"- {e.symbol}: {e.reason or 'error'} ({e.ts})")
    lines.append("")

    lines += ["## Advisor summary", ""]
    lines.append(summarize_events(events))
    lines.append("")

    return "\n".join(lines)


def write_report(text: str, out_dir: Path | str = Path("reports"), date: str | None = None) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    name = date or date_cls.today().isoformat()
    path = out / f"{name}.md"
    path.write_text(text, encoding="utf-8")
    return path

"""Daily markdown report: what the bot did, why, and what it refused to do."""

from __future__ import annotations

from datetime import date as date_cls
from pathlib import Path

from trades_ai.journal.trade_log import Journal


def _f(value) -> str:
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return "n/a"


def build_daily_report(journal: Journal, broker, date: str) -> str:
    lines: list[str] = [f"# Trading report {date}", ""]

    equity = broker.account_equity()
    events = journal.events()

    lines += ["## Summary", ""]
    lines.append(f"- Equity: {_f(equity)}")
    submitted = [e for e in events if e.kind == "order_submitted"]
    filled = [e for e in events if e.kind == "order_filled"]
    pnl = sum(float(e.payload.get("pnl", 0) or 0) for e in filled)
    lines.append(f"- Trades opened: {len(submitted)}")
    lines.append(f"- Trades closed: {len(filled)}")
    lines.append(f"- Realized P&L: {_f(pnl)}")
    lines.append("")

    lines += ["## Trades", ""]
    if not filled:
        lines.append("No trades closed today.")
    else:
        lines += ["| Symbol | Qty | Entry | Exit | P&L | Note |", "|---|---|---|---|---|---|"]
        for e in filled:
            p = e.payload
            lines.append(
                f"| {e.symbol} | {p.get('qty', '')} | {_f(p.get('entry'))} | "
                f"{_f(p.get('exit'))} | {_f(p.get('pnl'))} | {e.reason} |"
            )
    lines.append("")

    lines += ["## Open positions", ""]
    try:
        positions = broker.positions()
    except Exception:
        positions = []
    if not positions:
        lines.append("Flat.")
    else:
        lines += ["| Symbol | Qty | Avg entry | Market value |", "|---|---|---|---|"]
        for pos in positions:
            lines.append(
                f"| {pos.symbol} | {pos.qty} | {_f(pos.avg_entry_price)} | {_f(pos.market_value)} |"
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

    lines += ["## Errors", ""]
    errors = [e for e in events if e.kind == "error"]
    if not errors:
        lines.append("No errors.")
    else:
        for e in errors:
            lines.append(f"- {e.reason or 'error'} ({e.ts})")
    lines.append("")

    lines += ["## Advisor summary", ""]
    lines.append(_advisor_summary(events))
    lines.append("")

    return "\n".join(lines)


def _advisor_summary(events) -> str:
    from collections import Counter

    if not events:
        return "No activity to summarize."
    kinds = Counter(e.kind for e in events)
    parts = [f"{count} {kind}" for kind, count in sorted(kinds.items())]
    return "Activity: " + ", ".join(parts) + "."


def write_report(text: str, out_dir: Path | str = Path("reports"), date: str | None = None) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    name = date or date_cls.today().isoformat()
    path = out / f"{name}.md"
    path.write_text(text, encoding="utf-8")
    return path

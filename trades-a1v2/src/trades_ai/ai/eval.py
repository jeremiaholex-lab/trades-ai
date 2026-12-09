"""Shadow evaluation (Phase 4): what WOULD the AI's accepted entries have made?

Method (mirrors backtest/engine.py rules, standalone per decision):
  * Entry: first daily bar strictly after the decision timestamp, filled at
    its open plus costs (the decision's last closed bar is the signal bar).
  * Stop: the selected strategy's stop_price at the signal bar.
  * Exit: first bar whose low pierces the stop (fills at min(stop, open)),
    else the strategy's exit signal from the prior bar (fills next open),
    else still open at evaluation time (excluded from closed metrics).
  * Sizing: standalone at settings.equity with settings risk %, exactly like
    the engine's single-position math; costs = slippage + crypto fee.

Only ACCEPTED ENTER decisions are scored. Rejected cycles (llm_unavailable,
validation failures) and model NO_TRADE/EXIT/HOLD decisions are counted but
not scored. Stocks and crypto are reported separately - never pooled -
because their volatility/cost/24-7 structure differ enough to make a pooled
expectancy meaningless. The promotion gate (gate_verdict) is deliberately
strict; INSUFFICIENT_DATA is the expected verdict until weeks of shadow
decisions have accumulated.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

import pandas as pd

from trades_ai.backtest.engine import Trade
from trades_ai.backtest.metrics import Metrics, compute_metrics
from trades_ai.tools.parameter_grid import apply_parameters, find_parameter_card
from trades_ai.tools.strategy_cards import _build_strategy as _build_strategy_for_name

GATE_MIN_CLOSED_TRADES = 60
GATE_MIN_OBSERVATION_DAYS = 28
GATE_MIN_CLASS_TRADES = 15
GATE_MIN_PROFIT_FACTOR = 1.15
GATE_MAX_DRAWDOWN_PCT = 10.0
CALIBRATION_BANDS = ((0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 1.01))


@dataclass(frozen=True)
class HypotheticalOutcome:
    decision_ts: str
    symbol: str
    strategy: str
    confidence: float
    status: str  # closed | open | invalid | no_data
    entry_ts: str | None = None
    exit_ts: str | None = None
    entry_price: float | None = None
    exit_price: float | None = None
    qty: float | None = None
    pnl: float | None = None
    r_multiple: float | None = None
    exit_reason: str | None = None  # stop | signal | open_at_eval
    parameter_set: str | None = None


@dataclass(frozen=True)
class EvalReport:
    generated_at: str
    decisions_total: int
    accepted_decisions: int
    rejected_decisions: int
    accepted_enters: int
    model_no_trades: int
    model_exits: int
    model_holds: int
    outcomes: tuple[HypotheticalOutcome, ...]
    metrics_by_class: dict
    calibration: dict
    baseline_orders: int
    agreement_count: int
    agreement_rate: float | None
    observation_span_days: float
    gate_checks: dict
    verdict: str
    baseline_expectancy_by_class: dict = field(default_factory=dict)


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


def _cost(price: float, bps: float) -> float:
    return price * (bps / 10000.0)


def simulate_hypothetical(decision_ts, symbol: str, strategy_name: str, confidence: float,
                          bars: pd.DataFrame, settings, strategy,
                          parameter_set: str | None = None) -> HypotheticalOutcome:
    """One hypothetical trade, engine rules. Bar timestamps must be > the
    decision timestamp to be fillable (point-in-time: no same-bar fills)."""
    base = HypotheticalOutcome(
        decision_ts=str(decision_ts), symbol=symbol, strategy=strategy_name,
        confidence=float(confidence), status="no_data", parameter_set=parameter_set,
    )
    ts = _parse_ts(decision_ts)
    if ts is None or bars is None or len(bars) == 0:
        return base

    df = bars.sort_index()
    for col in ("open", "high", "low", "close"):
        if col not in df.columns:
            return base
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["open", "high", "low", "close"])
    if len(df) == 0:
        return base

    entry_pos = None
    for i, idx in enumerate(df.index):
        if pd.Timestamp(idx) > ts:
            entry_pos = i
            break
    if entry_pos is None or entry_pos == 0:
        return base
    signal_pos = entry_pos - 1

    is_crypto = "/" in symbol
    total_bps = settings.slippage_bps + (settings.crypto_fee_bps if is_crypto else 0.0)
    entry_raw = float(df["open"].iloc[entry_pos])
    entry = entry_raw + _cost(entry_raw, total_bps)
    if entry <= 0:
        return HypotheticalOutcome(**{**base.__dict__, "status": "invalid"})

    stop = float(strategy.stop_price(df, signal_pos))
    risk_per_share = entry - stop
    if risk_per_share <= 0:
        return HypotheticalOutcome(**{**base.__dict__, "status": "invalid"})

    equity = float(settings.equity)
    risk_budget = equity * (settings.risk_per_trade_pct / 100.0)
    qty = min(risk_budget / risk_per_share, equity / entry)
    if qty <= 0:
        return HypotheticalOutcome(**{**base.__dict__, "status": "invalid"})

    exits_series = None
    if hasattr(strategy, "exits"):
        try:
            candidate = strategy.exits(df)
            if candidate is not None and len(candidate) == len(df):
                exits_series = candidate
        except Exception:
            exits_series = None

    entry_ts_str = df.index[entry_pos].isoformat()
    exit_pos = None
    exit_raw = None
    exit_reason = None
    for j in range(entry_pos, len(df)):
        bar_open = float(df["open"].iloc[j])
        if float(df["low"].iloc[j]) <= stop:
            exit_pos, exit_raw, exit_reason = j, min(stop, bar_open), "stop"
            break
        if exits_series is not None and j >= 1 and bool(exits_series.iloc[j - 1]):
            exit_pos, exit_raw, exit_reason = j, bar_open, "signal"
            break

    if exit_pos is None:
        return HypotheticalOutcome(
            decision_ts=str(decision_ts), symbol=symbol, strategy=strategy_name,
            confidence=float(confidence), status="open",
            entry_ts=entry_ts_str, entry_price=entry, qty=qty,
            exit_reason="open_at_eval", parameter_set=parameter_set,
        )

    exit_price = exit_raw - _cost(exit_raw, total_bps)
    pnl_per_share = exit_price - entry
    return HypotheticalOutcome(
        decision_ts=str(decision_ts), symbol=symbol, strategy=strategy_name,
        confidence=float(confidence), status="closed",
        entry_ts=entry_ts_str, exit_ts=df.index[exit_pos].isoformat(),
        entry_price=entry, exit_price=exit_price, qty=qty,
        pnl=pnl_per_share * qty, r_multiple=pnl_per_share / risk_per_share,
        exit_reason=exit_reason, parameter_set=parameter_set,
    )


def metrics_for_outcomes(outcomes, equity: float) -> Metrics:
    """Engine-consistent metrics over closed outcomes (chronological by exit)."""
    closed = [o for o in outcomes if o.status == "closed" and o.pnl is not None]
    equity = float(equity)
    if not closed:
        empty = pd.Series(dtype=float)
        return compute_metrics([], empty, equity)
    ordered = sorted(closed, key=lambda o: (o.exit_ts or "", o.decision_ts))
    trades = [
        Trade(
            symbol=o.symbol,
            entry_ts=pd.Timestamp(o.entry_ts),
            entry_price=float(o.entry_price),
            exit_ts=pd.Timestamp(o.exit_ts),
            exit_price=float(o.exit_price),
            qty=float(o.qty),
            pnl=float(o.pnl),
            r_multiple=float(o.r_multiple),
            exit_reason=o.exit_reason or "signal",
        )
        for o in ordered
    ]
    equity_values = [equity]
    running = equity
    for o in ordered:
        running += float(o.pnl)
        equity_values.append(running)
    curve_index = pd.DatetimeIndex([pd.Timestamp(ordered[0].entry_ts)] + [pd.Timestamp(o.exit_ts) for o in ordered])
    curve = pd.Series(equity_values, index=curve_index)
    return compute_metrics(trades, curve, equity)


def _asset_class(symbol: str) -> str:
    return "crypto" if "/" in symbol else "stock"


def blended_baseline_expectancy(cards) -> dict[str, float]:
    """Trade-weighted baseline expectancy per asset class from enabled cards."""
    totals: dict[str, list[float]] = {}
    for card in cards or []:
        if not card.enabled:
            continue
        cls = _asset_class(card.symbol)
        weighted, trades = totals.get(cls, (0.0, 0.0))
        totals[cls] = (weighted + card.expectancy_r * card.trades, trades + card.trades)
    return {cls: (weighted / trades if trades else 0.0) for cls, (weighted, trades) in totals.items()}


def gate_verdict(closed_by_class: dict, metrics_by_class: dict, span_days: float,
                 calibration: dict, baseline_expectancy_by_class: dict | None = None) -> tuple[str, dict]:
    """Promotion gate. Returns (verdict, checks). Verdicts:
    INSUFFICIENT_DATA | NOT_PROMOTED | PROMOTE_CANDIDATE (for paper phase)."""
    total_closed = sum(len(v) for v in closed_by_class.values())
    class_evidence = [c for c, outs in closed_by_class.items() if len(outs) >= GATE_MIN_CLASS_TRADES]
    class_fails = [
        c for c in class_evidence
        if metrics_by_class[c].expectancy_r <= 0
        or metrics_by_class[c].profit_factor < GATE_MIN_PROFIT_FACTOR
        or metrics_by_class[c].max_drawdown_pct >= GATE_MAX_DRAWDOWN_PCT
    ]
    baseline_fails = []
    if baseline_expectancy_by_class:
        for cls in class_evidence:
            baseline_exp = baseline_expectancy_by_class.get(cls)
            if baseline_exp is not None and metrics_by_class[cls].expectancy_r <= baseline_exp:
                baseline_fails.append(cls)
    low = [o for outs in calibration.values() for o in outs if o.confidence < 0.7]
    high = [o for outs in calibration.values() for o in outs if o.confidence >= 0.7]
    calibration_ok = None
    if len(low) >= 10 and len(high) >= 10:
        mean_low = sum(float(o.r_multiple or 0.0) for o in low) / len(low)
        mean_high = sum(float(o.r_multiple or 0.0) for o in high) / len(high)
        calibration_ok = mean_high > mean_low

    checks = {
        "closed_trades>=60": total_closed >= GATE_MIN_CLOSED_TRADES,
        "observation>=28d": span_days >= GATE_MIN_OBSERVATION_DAYS,
        "class_expectancy_pf_dd": bool(class_evidence) and not class_fails,
        "calibration_high>low": calibration_ok,
        "beats_baseline_expectancy": (bool(class_evidence) and not baseline_fails)
        if baseline_expectancy_by_class else None,
    }

    sufficiently_sampled = total_closed >= GATE_MIN_CLOSED_TRADES and span_days >= GATE_MIN_OBSERVATION_DAYS
    if sufficiently_sampled and (class_fails or baseline_fails or calibration_ok is False):
        return "NOT_PROMOTED", checks
    if sufficiently_sampled and class_evidence and calibration_ok and not baseline_fails:
        return "PROMOTE_CANDIDATE", checks
    return "INSUFFICIENT_DATA", checks


def evaluate_decisions(events, settings, bars_provider, generated_at: str | None = None,
                       baseline_cards=None, parameter_cards=None) -> EvalReport:
    """Score accepted ENTER shadow decisions in journal events.

    bars_provider(symbol) -> DataFrame (daily bars). Exceptions from the
    provider become no_data outcomes rather than failing the whole report.
    """
    ai_events = [e for e in (events or []) if getattr(e, "kind", None) == "ai_decision"]
    accepted = [e for e in ai_events if (getattr(e, "payload", None) or {}).get("accepted")]
    enters = [e for e in accepted if e.payload.get("action") == "ENTER"]

    timestamps = [t for t in (_parse_ts(getattr(e, "ts", None)) for e in ai_events) if t is not None]
    span_days = float((max(timestamps) - min(timestamps)).total_seconds() / 86400.0) if len(timestamps) >= 2 else 0.0

    bars_cache: dict[str, object] = {}

    def bars_for(symbol):
        if symbol not in bars_cache:
            try:
                bars_cache[symbol] = bars_provider(symbol)
            except Exception:
                bars_cache[symbol] = None
        return bars_cache[symbol]

    outcomes: list[HypotheticalOutcome] = []
    for event in enters:
        payload = event.payload or {}
        symbol = str(payload.get("symbol") or event.symbol)
        strategy_name = str(payload.get("strategy") or "")
        confidence = float(payload.get("confidence") or 0.0)
        try:
            strategy = _build_strategy_for_name(strategy_name, settings)
        except Exception:
            outcomes.append(HypotheticalOutcome(str(event.ts), symbol, strategy_name, confidence, "invalid"))
            continue
        selected_label = payload.get("parameter_set")
        if selected_label:
            param_card = find_parameter_card(parameter_cards or (), strategy_name, symbol, str(selected_label))
            if param_card is None or not param_card.enabled:
                outcomes.append(HypotheticalOutcome(
                    str(event.ts), symbol, strategy_name, confidence, "invalid",
                    parameter_set=str(selected_label)))
                continue
            apply_parameters(strategy, param_card.parameters)
        bars = bars_for(symbol)
        if bars is None:
            outcomes.append(HypotheticalOutcome(str(event.ts), symbol, strategy_name, confidence, "no_data"))
            continue
        outcomes.append(simulate_hypothetical(
            event.ts, symbol, strategy_name, confidence, bars, settings, strategy,
            parameter_set=str(selected_label) if selected_label else None))

    closed = [o for o in outcomes if o.status == "closed"]
    closed_by_class: dict[str, list[HypotheticalOutcome]] = {"stock": [], "crypto": []}
    for o in closed:
        closed_by_class[_asset_class(o.symbol)].append(o)
    metrics_by_class = {cls: metrics_for_outcomes(outs, float(settings.equity)) for cls, outs in closed_by_class.items()}

    calibration: dict[str, list[HypotheticalOutcome]] = {}
    for lo, hi in CALIBRATION_BANDS:
        label = f"{lo:.1f}-{min(hi, 1.0):.1f}"
        calibration[label] = [o for o in closed if lo <= o.confidence < hi]

    baseline_keys = set()
    baseline_orders = 0
    for e in events or []:
        if getattr(e, "kind", None) != "order_submitted":
            continue
        payload = getattr(e, "payload", None) or {}
        if payload.get("exit") or payload.get("dry_run"):
            continue
        baseline_orders += 1
        ts = _parse_ts(getattr(e, "ts", None))
        day = ts.date().isoformat() if ts is not None else ""
        baseline_keys.add((day, str(e.symbol), str(payload.get("strategy") or "")))
    agreement_count = 0
    for e in enters:
        payload = e.payload or {}
        ts = _parse_ts(getattr(e, "ts", None))
        day = ts.date().isoformat() if ts is not None else ""
        if (day, str(payload.get("symbol") or e.symbol), str(payload.get("strategy") or "")) in baseline_keys:
            agreement_count += 1
    agreement_rate = (agreement_count / len(enters)) if enters else None

    baseline_by_class = blended_baseline_expectancy(baseline_cards) if baseline_cards else {}
    verdict, checks = gate_verdict(
        closed_by_class, metrics_by_class, span_days, calibration,
        baseline_expectancy_by_class=baseline_by_class or None,
    )

    return EvalReport(
        generated_at=generated_at or datetime.now(timezone.utc).isoformat(),
        decisions_total=len(ai_events),
        accepted_decisions=len(accepted),
        rejected_decisions=len(ai_events) - len(accepted),
        accepted_enters=len(enters),
        model_no_trades=sum(1 for e in accepted if e.payload.get("action") == "NO_TRADE"),
        model_exits=sum(1 for e in accepted if e.payload.get("action") == "EXIT"),
        model_holds=sum(1 for e in accepted if e.payload.get("action") == "HOLD"),
        outcomes=tuple(outcomes),
        metrics_by_class=metrics_by_class,
        calibration=calibration,
        baseline_orders=baseline_orders,
        agreement_count=agreement_count,
        agreement_rate=agreement_rate,
        observation_span_days=span_days,
        gate_checks=checks,
        verdict=verdict,
        baseline_expectancy_by_class=baseline_by_class,
    )


def default_lookback_days(events, minimum: int = 120) -> int:
    timestamps = [t for t in (_parse_ts(getattr(e, "ts", None)) for e in (events or []) if getattr(e, "kind", None) == "ai_decision") if t is not None]
    if not timestamps:
        return minimum
    days = (pd.Timestamp.now(tz="UTC") - min(timestamps)).days + 14
    return max(minimum, int(days))


def _fmt(value, digits: int = 3) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return "n/a"


def build_eval_report(report: EvalReport) -> str:
    """Deterministic markdown for a given EvalReport (generated_at is data)."""
    lines = [
        "# AI shadow evaluation (ai-eval)",
        "",
        f"Generated: {report.generated_at}",
        "",
        "## Verdict",
        "",
        f"**{report.verdict}**",
        "",
    ]
    for check, passed in report.gate_checks.items():
        mark = "x" if passed else " "
        lines.append(f"- [{mark}] {check}")
    lines += [
        "",
        "## Decisions summary",
        "",
        f"- AI decisions journaled: {report.decisions_total} "
        f"(accepted {report.accepted_decisions}, rejected {report.rejected_decisions})",
        f"- Accepted ENTER decisions scored: {report.accepted_enters}",
        f"- Model NO_TRADE / EXIT / HOLD (accepted): {report.model_no_trades} / {report.model_exits} / {report.model_holds}",
        f"- Observation span: {report.observation_span_days:.1f} days",
        f"- Baseline entry orders in journal (non-dry-run): {report.baseline_orders}",
        f"- Agreement (AI ENTER matches baseline order same day/symbol/strategy): "
        f"{report.agreement_count}/{report.accepted_enters} "
        f"({_fmt(report.agreement_rate * 100, 1) + '%' if report.agreement_rate is not None else 'n/a'})",
        "",
        "## Hypothetical results by asset class (never pooled)",
        "",
    ]
    for cls, title in (("stock", "Stocks"), ("crypto", "Crypto")):
        m = report.metrics_by_class.get(cls)
        outs = [o for o in report.outcomes if _asset_class(o.symbol) == cls]
        closed = [o for o in outs if o.status == "closed"]
        pending = sum(1 for o in outs if o.status == "open")
        lines.append(f"### {title}")
        lines.append("")
        baseline_exp = report.baseline_expectancy_by_class.get(cls)
        if baseline_exp is not None:
            lines.append(f"- Baseline blended expectancy (backtest cards): {_fmt(baseline_exp)}R")
        if m is None or not closed:
            lines.append("- No closed hypothetical trades yet.")
        else:
            lines.append(
                f"- Closed trades: {m.trades} | win rate: {_fmt(m.win_rate * 100, 1)}% | "
                f"expectancy: {_fmt(m.expectancy_r)}R | profit factor: {_fmt(m.profit_factor)} | "
                f"max DD: {_fmt(m.max_drawdown_pct, 1)}% | return: {_fmt(m.total_return_pct, 1)}%"
            )
        lines.append(f"- Pending (still open at eval): {pending} | invalid/no-data: {len(outs) - len(closed) - pending}")
        lines.append("")

    lines += ["## Calibration by confidence band (closed ENTERs only)", ""]
    lines.append("| Band | Trades | Win rate | Expectancy (R) |")
    lines.append("|---|---|---|---|")
    for label, outs in report.calibration.items():
        if outs:
            rs = [float(o.r_multiple or 0.0) for o in outs]
            wins = sum(1 for r in rs if r > 0)
            lines.append(f"| {label} | {len(outs)} | {_fmt(wins / len(outs) * 100, 1)}% | {_fmt(sum(rs) / len(rs))} |")
        else:
            lines.append(f"| {label} | 0 | n/a | n/a |")
    lines += [
        "",
        "## Method and limits",
        "",
        "- Standalone hypothetical sizing at settings equity and 1% risk (engine rules);",
        "  fills at next bar open after the decision, strategy stop/exit rules, costs charged.",
        "- Still-open hypotheticals are excluded from closed metrics (counted above).",
        "- Rejected cycles (provider/validation failures) are counted, not scored -",
        "  a high rejection rate itself blocks promotion evidence.",
        "- Agreement compares same-day baseline entry orders (non-dry-run) by symbol+strategy.",
        "- Promotion additionally requires the Phase 5 paper gate (60+ EXECUTED trades).",
        "",
    ]
    return "\n".join(lines)

"""Paper execution of AI decisions (Phase 5): bounded, risk-gated, journaled.

run_paper_cycle decides exactly like shadow mode, then executes ONLY:
  * ENTER for an accepted decision, through the same RiskManager.size()
    checks and broker.submit_entry() path the baseline uses - deterministic
    stop from the selected strategy, journaled BEFORE submission with a
    signal-derived client order id (DRYRUN- prefixed in dry runs so a
    rehearsal can never burn the real dedup id, mirroring the v1 fix).
  * EXIT for an accepted decision, only for positions this AI opened
    (journal payload source="ai"), via broker.submit_exit().

Hard bounds (no AI decision can override these):
  * stocks only when the market is open (crypto is 24/7 by design)
  * daily halt re-checked before ENTER (EXIT is never halt-blocked)
  * never add to a held symbol, never exceed max positions / 1% sizing
    (RiskManager enforces), never widen a stop (executor never touches
    an existing position's stop; baseline protection logic owns stops)

Every outcome - submitted, skipped (held/halt/market/risk/duplicate),
failed, or not attempted - is recorded in the ai_decision payload's
"execution" dict so the daily report and Phase 4-style evaluation can
distinguish model decisions from execution results.
"""

from __future__ import annotations

import hashlib
from datetime import datetime

from trades_ai.ai.client import LLMClient
from trades_ai.ai.decision import ACTION_ENTER, ACTION_EXIT, ACTION_NO_TRADE, Decision, decide
from trades_ai.ai.prompt import PROMPT_VERSION, build_user_prompt
from trades_ai.ai.shadow import _journal_ai_decision, build_shadow_packet
from trades_ai.tools.parameter_grid import ParameterSet, apply_parameters, find_parameter_card
from trades_ai.tools.strategy_cards import _build_strategy as _build_strategy_for_name


def _open_entries_like(events, include_dry: bool) -> dict[str, dict]:
    """Open entry payloads by symbol (scheduler._open_entries logic, with
    dry-run entries included only when this cycle itself is a dry run)."""
    entries: dict[str, dict] = {}
    for event in events or []:
        payload = getattr(event, "payload", None) or {}
        if getattr(event, "kind", None) == "order_submitted" and not payload.get("exit"):
            if payload.get("dry_run") and not include_dry:
                continue
            entries[str(event.symbol)] = dict(payload)
        elif getattr(event, "kind", None) == "order_filled":
            entries.pop(str(event.symbol), None)
    return entries


def _closed_bars(market, symbol: str, now):
    """Mirror of scheduler._closed_bars: never trade on today's partial bar."""
    bars = market.bars(symbol, lookback_days=120)
    if bars is None or len(bars) == 0:
        return bars
    try:
        if getattr(bars.index[-1], "date", lambda: None)() == now.date():
            return bars.iloc[:-1]
    except Exception:
        pass
    return bars


def _available_cash(broker, equity: float) -> float:
    getter = getattr(broker, "available_cash", None)
    if callable(getter):
        try:
            return float(getter())
        except Exception:
            pass
    return float(equity)


def _market_open_for(broker, symbol: str) -> bool:
    """Stocks: only when the broker says the market is open. Crypto: 24/7."""
    if "/" in symbol:
        return True
    fn = getattr(broker, "is_market_open", None)
    if not callable(fn):
        return True
    try:
        return bool(fn())
    except Exception:
        return False


def _positions_by_symbol(broker) -> dict[str, object]:
    try:
        return {str(p.symbol): p for p in broker.positions()}
    except Exception:
        return {}


def _execute_enter(decision, settings, market, journal, broker, risk, now, dry_run, parameter_cards=()) -> dict:
    symbol = decision.symbol
    strategy_name = decision.strategy

    bars = _closed_bars(market, symbol, now)
    if bars is None or len(bars) < 30:
        return {"status": "skipped", "reason": "insufficient_bars", "kind": "entry"}

    entries = _open_entries_like(journal.events(), include_dry=dry_run)
    positions = _positions_by_symbol(broker)
    held_symbols = set(entries) | set(positions)
    if symbol in held_symbols:
        return {"status": "skipped", "reason": "already_held", "kind": "entry"}

    if not dry_run:
        try:
            if symbol in broker.open_order_symbols():
                return {"status": "skipped", "reason": "already_open_order", "kind": "entry"}
        except Exception:
            pass

    if not _market_open_for(broker, symbol):
        return {"status": "skipped", "reason": "market_closed", "kind": "entry"}

    try:
        equity = float(broker.account_equity())
        day_pnl = float(broker.day_pnl())
    except Exception as exc:
        return {"status": "skipped", "reason": f"account_unavailable:{type(exc).__name__}", "kind": "entry"}

    if risk.daily_halt(day_pnl, equity):
        return {"status": "skipped", "reason": "daily_halt", "kind": "entry"}

    price = float(bars["close"].iloc[-1])
    strategy = _build_strategy_for_name(strategy_name, settings)
    # Phase 6: apply the validated parameter selection (defense in depth -
    # validation already enforced proven sets, execution re-checks).
    if decision.parameter_set:
        card = find_parameter_card(parameter_cards, strategy_name, symbol, decision.parameter_set)
        if card is None or not card.enabled:
            return {"status": "skipped", "reason": "parameter_not_proven", "kind": "entry"}
        params = card.parameters
    else:
        params = ParameterSet(
            lookback=int(getattr(strategy, "lookback", 20)),
            atr_stop_mult=float(getattr(strategy, "atr_stop_mult", 2.0)),
        )
    apply_parameters(strategy, params)
    stop = float(strategy.stop_price(bars, len(bars) - 1))

    sized = risk.size(
        symbol=symbol,
        price=price,
        stop_price=stop,
        equity=equity,
        open_positions=len(held_symbols),
        day_pnl=day_pnl,
        held_symbols=held_symbols,
        cash=_available_cash(broker, equity),
    )
    if not sized.allowed:
        return {"status": "risk_rejected", "reason": sized.reason, "kind": "entry", "qty": None, "stop_price": stop}

    bar_ts = bars.index[-1]
    coid = f"AI-{symbol.replace('/', '-')}-{bar_ts:%Y%m%d}-{strategy_name}"
    if not dry_run and journal.has_client_order_id(coid):
        return {"status": "skipped", "reason": "duplicate_order", "kind": "entry", "client_order_id": coid}

    recorded_coid = coid if not dry_run else f"DRYRUN-{coid}"
    journal.record(
        "order_submitted",
        symbol,
        {
            "client_order_id": recorded_coid,
            "qty": sized.qty,
            "price": price,
            "stop_price": sized.stop_price,
            "strategy": strategy_name,
            "dry_run": dry_run,
            "source": "ai",
            "parameters": {"lookback": params.lookback, "atr_stop_mult": params.atr_stop_mult},
            "parameter_set": params.label,
            "ai_confidence": decision.confidence,
            "ai_thesis": decision.thesis,
        },
        f"ai {strategy_name} entry{'' if not dry_run else ' (dry run)'}: {sized.reason}",
    )
    if not dry_run:
        try:
            broker.submit_entry(symbol, sized.qty, sized.stop_price, coid)
        except Exception as exc:
            journal.record(
                "order_failed", symbol, {"client_order_id": coid, "source": "ai"},
                f"ai entry rejected by broker: {type(exc).__name__}: {exc}",
            )
            return {"status": "failed", "kind": "entry", "reason": str(exc),
                    "error_type": type(exc).__name__, "client_order_id": recorded_coid}
    return {
        "status": "submitted", "kind": "entry", "qty": sized.qty, "price": price,
        "stop_price": sized.stop_price, "client_order_id": recorded_coid,
        "parameters": {"lookback": params.lookback, "atr_stop_mult": params.atr_stop_mult},
        "parameter_set": params.label,
    }


def _execute_exit(decision, settings, market, journal, broker, now, dry_run) -> dict:
    symbol = decision.symbol
    entries = _open_entries_like(journal.events(), include_dry=dry_run)
    entry = entries.get(symbol)
    positions = _positions_by_symbol(broker)

    if entry is None:
        reason = "not_ai_opened" if symbol in positions else "not_held"
        return {"status": "skipped", "reason": reason, "kind": "exit"}
    if entry.get("source") != "ai":
        return {"status": "skipped", "reason": "not_ai_opened", "kind": "exit"}

    position = positions.get(symbol)
    if position is None:
        return {"status": "skipped", "reason": "not_held", "kind": "exit"}

    if not _market_open_for(broker, symbol):
        return {"status": "skipped", "reason": "market_closed", "kind": "exit"}

    qty = float(position.qty)
    base_coid = str(entry.get("client_order_id") or symbol.replace("/", "-"))
    if base_coid.startswith("DRYRUN-"):
        base_coid = base_coid[len("DRYRUN-"):]
    coid = f"{base_coid}-ai-exit"
    if not dry_run and journal.has_client_order_id(coid):
        return {"status": "skipped", "reason": "duplicate_order", "kind": "exit", "client_order_id": coid}

    recorded_coid = coid if not dry_run else f"DRYRUN-{coid}"
    journal.record(
        "order_submitted",
        symbol,
        {"client_order_id": recorded_coid, "qty": qty, "exit": True, "dry_run": dry_run, "source": "ai"},
        f"ai exit{'' if not dry_run else ' (dry run)'}: {decision.thesis}",
    )
    if not dry_run:
        try:
            broker.submit_exit(symbol, qty, coid)
        except Exception as exc:
            journal.record(
                "order_failed", symbol, {"client_order_id": coid, "source": "ai"},
                f"ai exit rejected by broker: {type(exc).__name__}: {exc}",
            )
            return {"status": "failed", "kind": "exit", "reason": str(exc),
                    "error_type": type(exc).__name__, "client_order_id": recorded_coid}
    return {"status": "submitted", "kind": "exit", "qty": qty, "client_order_id": recorded_coid}


def run_paper_cycle(settings, market, journal, broker, risk, client=None, feed=None,
                    now=None, dry_run: bool = False, top_n: int = 5, news_n: int = 3):
    """Decide like shadow, then execute within bounds. Returns
    (decision, execution_dict). Journals one ai_decision event (mode=paper,
    execution=...) plus any order events the execution itself creates."""
    packet = None
    prompt_hash = None
    execution: dict = {"status": "not_attempted", "reason": "not_executed"}
    try:
        packet = build_shadow_packet(
            settings, market, journal, broker, feed=feed, now=now, top_n=top_n, news_n=news_n
        )
        prompt_hash = hashlib.sha256(build_user_prompt(packet).encode("utf-8")).hexdigest()
        decision = decide(packet, client or LLMClient(settings))
    except Exception as exc:
        decision = Decision(
            action=ACTION_NO_TRADE, symbol=None, strategy=None, confidence=0.0,
            thesis="", evidence=(), accepted=False,
            rejection_reason=f"packet_error:{type(exc).__name__}",
        )
        _journal_ai_decision(journal, decision, settings, packet, prompt_hash, "paper", dry_run, execution)
        return decision, execution

    effective_now = now if isinstance(now, datetime) else datetime.now().astimezone()
    try:
        if decision.accepted and decision.action == ACTION_ENTER:
            execution = _execute_enter(
                decision, settings, market, journal, broker, risk, effective_now, dry_run,
                parameter_cards=packet.parameter_cards if packet else (),
            )
        elif decision.accepted and decision.action == ACTION_EXIT:
            execution = _execute_exit(decision, settings, market, journal, broker, effective_now, dry_run)
        elif not decision.accepted:
            execution = {"status": "not_attempted", "reason": f"decision_rejected:{decision.rejection_reason}"}
        else:
            execution = {"status": "not_attempted", "reason": f"action_{decision.action.lower()}_no_execution"}
    except Exception as exc:
        execution = {"status": "failed", "reason": f"execution_error:{type(exc).__name__}"}

    _journal_ai_decision(journal, decision, settings, packet, prompt_hash, "paper", dry_run, execution)
    return decision, execution

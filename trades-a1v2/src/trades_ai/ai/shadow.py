"""Shadow mode (Phase 3): run the AI decision cycle, journal it, trade nothing.

run_shadow_cycle is the only caller of decide() in production code for now.
It builds a DecisionPacket exclusively from Phase 1 tools + the baseline
strategy cards, asks the model, and writes ONE ai_decision journal event
(action/confidence/evidence/thesis, prompt version + model, and a SHA-256
hash of the exact rendered prompt as the tool-snapshot fingerprint).
Packet-build failures become a journaled NO_TRADE (packet_error) rather
than an exception - shadow mode must never be able to break the baseline
cycle that hosts it (the scheduler wraps this again for good measure).
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path

from trades_ai.ai.client import LLMClient
from trades_ai.ai.decision import ACTION_NO_TRADE, Decision, decide
from trades_ai.ai.prompt import PROMPT_VERSION, DecisionPacket, build_user_prompt
from trades_ai.tools.account_state import build_account_state
from trades_ai.tools.journal_stats import stats_from_journal
from trades_ai.tools.market_snapshot import REGIME_HIGH_VOL, snapshot_for_symbol
from trades_ai.tools.news_digest import digest_from_feed
from trades_ai.tools.parameter_grid import approved_parameter_cards, load_parameter_grid
from trades_ai.tools.scanner import scan_universe
from trades_ai.tools.strategy_cards import approved_menu, load_baseline_cards

PROJECT_ROOT = Path(__file__).resolve().parents[3]
BASELINE_PATH = PROJECT_ROOT / "BASELINE.md"
PARAMETER_GRID_PATH = PROJECT_ROOT / "PARAMETER_GRID.md"


def _approved_cards():
    if not BASELINE_PATH.exists():
        return ()
    return approved_menu(load_baseline_cards(BASELINE_PATH))


def _approved_parameter_cards():
    if not PARAMETER_GRID_PATH.exists():
        return ()
    return approved_parameter_cards(load_parameter_grid(PARAMETER_GRID_PATH))


def build_shadow_packet(settings, market, journal, broker, feed=None, now=None,
                          top_n: int = 5, news_n: int = 3) -> DecisionPacket:
    """Assemble one decision packet from live tools. as_of is stamped from
    `now` (the cycle time): live adapters describe knowledge at fetch time."""
    if feed is None:
        from trades_ai.data.news import NewsFeed

        feed = NewsFeed(settings)
    as_of = now.isoformat() if isinstance(now, datetime) else (str(now) if now else datetime.now(timezone.utc).isoformat())

    candidates = tuple(scan_universe(settings, market)[:top_n])
    account = build_account_state(broker, max_positions=settings.max_positions)

    snapshots = {}
    wanted = [c.symbol for c in candidates] + [p.symbol for p in account.positions]
    for symbol in dict.fromkeys(wanted):
        try:
            snapshots[symbol] = snapshot_for_symbol(market, symbol)
        except Exception:
            continue

    news = {
        c.symbol: digest_from_feed(feed, c.symbol, as_of=now, limit=15)
        for c in candidates[:news_n]
    }

    cards = _approved_cards()
    approved_by_symbol: dict[str, list[str]] = {}
    for card in cards:
        approved_by_symbol.setdefault(card.symbol, []).append(card.strategy)

    regime_allowed = {}
    snap_by_symbol = snapshots
    for cand in candidates:
        snap = snap_by_symbol.get(cand.symbol)
        if snap is not None and snap.regime == REGIME_HIGH_VOL:
            regime_allowed[cand.symbol] = ()
        else:
            regime_allowed[cand.symbol] = tuple(approved_by_symbol.get(cand.symbol, ()))

    return DecisionPacket(
        candidates=candidates,
        snapshots=snapshots,
        news=news,
        journal_stats=stats_from_journal(journal),
        strategy_cards=cards,
        parameter_cards=_approved_parameter_cards(),
        account=account,
        regime_allowed=regime_allowed,
        as_of=as_of,
    )


def _journal_ai_decision(journal, decision, settings, packet, prompt_hash, mode,
                         dry_run: bool, execution: dict | None = None) -> None:
    """One ai_decision journal event (shared by shadow and paper modes)."""
    payload = {
        "mode": mode,
        "action": decision.action,
        "symbol": decision.symbol,
        "strategy": decision.strategy,
        "parameter_set": decision.parameter_set,
        "confidence": decision.confidence,
        "thesis": decision.thesis,
        "evidence": list(decision.evidence),
        "accepted": decision.accepted,
        "rejection_reason": decision.rejection_reason,
        "prompt_version": PROMPT_VERSION,
        "model": settings.llm_model or "gpt-4o-mini",
        "prompt_hash": prompt_hash,
        "candidates": [c.symbol for c in packet.candidates] if packet else [],
        "regimes": {s: snap.regime for s, snap in packet.snapshots.items()} if packet else {},
        "dry_run": dry_run,
    }
    if execution is not None:
        payload["execution"] = execution
    reason = f"ai {mode} {decision.action} accepted={str(decision.accepted).lower()}"
    if decision.rejection_reason:
        reason += f" rejected:{decision.rejection_reason}"
    journal.record("ai_decision", decision.symbol or "-", payload, reason)


def run_shadow_cycle(settings, market, journal, broker, client=None, feed=None,
                       now=None, dry_run: bool = False, top_n: int = 5, news_n: int = 3) -> Decision:
    """Build packet -> decide -> journal ai_decision. Returns the Decision
    (accepted NO_TRADE included; failures are Decision objects, not raises,
    unless journaling itself fails)."""
    packet: DecisionPacket | None = None
    prompt_hash: str | None = None
    try:
        packet = build_shadow_packet(
            settings, market, journal, broker, feed=feed, now=now, top_n=top_n, news_n=news_n
        )
        prompt_hash = hashlib.sha256(build_user_prompt(packet).encode("utf-8")).hexdigest()
        decision = decide(packet, client or LLMClient(settings))
    except Exception as exc:
        decision = Decision(
            action=ACTION_NO_TRADE,
            symbol=None,
            strategy=None,
            confidence=0.0,
            thesis="",
            evidence=(),
            accepted=False,
            rejection_reason=f"packet_error:{type(exc).__name__}",
        )

    _journal_ai_decision(journal, decision, settings, packet, prompt_hash, "shadow", dry_run)
    return decision

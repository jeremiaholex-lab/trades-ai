"""AI decision + validation: the model proposes, this module disposes.

decide() NEVER raises for model/parse/validation problems. Every failure
mode returns a NO_TRADE decision with accepted=False and a machine-readable
rejection_reason (fail-closed). A model-emitted NO_TRADE that passes
validation returns accepted=True.

Validation layers, in order:
  1. Parse: JSON object (code fences tolerated), exact key set, strict types.
  2. Allowlist: action enum; ENTER symbol must be a scanner candidate;
     strategy must be an approved (gate-passing) card for that symbol and
     permitted by the deterministic regime restriction when present;
     EXIT/HOLD symbol must be held or in the packet.
  3. Evidence: every citation must be a minted packet evidence ID;
     ENTER needs >= 2 distinct IDs.
  4. Grounding: decimal/thousands numbers quoted in the thesis must match
     a packet numeric value (raw, percent, or absolute form) within 1%.
  5. Confidence: numeric 0..1; ENTER requires >= MIN_ENTER_CONFIDENCE.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from trades_ai.ai.client import LLMUnavailable
from trades_ai.ai.prompt import SYSTEM_PROMPT, DecisionPacket, build_user_prompt, evidence_ids

ACTION_ENTER = "ENTER"
ACTION_EXIT = "EXIT"
ACTION_HOLD = "HOLD"
ACTION_NO_TRADE = "NO_TRADE"
ACTIONS = (ACTION_ENTER, ACTION_EXIT, ACTION_HOLD, ACTION_NO_TRADE)

MIN_ENTER_CONFIDENCE = 0.5
MIN_ENTER_EVIDENCE = 2
MIN_THESIS_LEN = 10

ALLOWED_KEYS = {"action", "symbol", "strategy", "parameter_set", "confidence", "thesis", "evidence"}
_NUMBER_RE = re.compile(r"\$?\s*(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d+)")


@dataclass(frozen=True)
class Decision:
    action: str
    symbol: str | None
    strategy: str | None
    confidence: float
    thesis: str
    evidence: tuple[str, ...]
    accepted: bool
    rejection_reason: str | None = None
    parameter_set: str | None = None


def _rejected(reason: str, confidence: float = 0.0) -> Decision:
    return Decision(
        action=ACTION_NO_TRADE,
        symbol=None,
        strategy=None,
        confidence=confidence,
        thesis="",
        evidence=(),
        accepted=False,
        rejection_reason=reason,
    )


def _parse_model_json(text: str) -> dict:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        lines = lines[1:-1] if len(lines) >= 2 and lines[-1].strip().startswith("```") else lines[1:]
        cleaned = "\n".join(lines).strip()
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError("model reply is not a JSON object")
    return parsed


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _allowed_numbers(packet: DecisionPacket, confidence: float) -> list[float]:
    """Packet numbers a thesis may quote. Rates may be quoted raw (0.05) or
    as percent (5.0); prices/levels only raw - otherwise any invented price
    can spuriously match some value's x100 form. Dollar volume is excluded
    (not rendered in the prompt, and its tolerance would ground anything)."""
    values: list[float] = []

    def add_raw(v):
        if v is None:
            return
        try:
            values.append(float(v))
        except (TypeError, ValueError):
            return

    def add_rate(v):
        if v is None:
            return
        try:
            f = float(v)
        except (TypeError, ValueError):
            return
        values.extend([f, abs(f), f * 100.0, abs(f) * 100.0])

    add_raw(confidence)
    for cand in packet.candidates:
        add_raw(cand.close); add_raw(cand.score); add_raw(cand.vol_adj_momentum)
        add_rate(cand.momentum_20d)
    for snap in packet.snapshots.values():
        add_raw(snap.close); add_raw(snap.atr_14)
        add_rate(snap.ret_5d); add_rate(snap.ret_20d); add_rate(snap.atr_pct)
        add_rate(snap.dist_to_20d_high_pct); add_rate(snap.slope_20d_per_day)
    for card in packet.strategy_cards:
        add_rate(card.win_rate)
        add_raw(card.expectancy_r); add_raw(card.profit_factor)
        add_raw(card.max_drawdown_pct); add_raw(card.total_return_pct); add_raw(float(card.trades))
    if packet.journal_stats is not None:
        for block in [packet.journal_stats.overall, *packet.journal_stats.by_symbol.values()]:
            add_rate(block.win_rate); add_raw(block.avg_pnl); add_raw(block.profit_factor)
            add_raw(float(block.trades))
    if packet.account is not None:
        add_raw(packet.account.daily_loss_pct_used)
        add_raw(float(packet.account.position_count))
        for pos in packet.account.positions:
            add_raw(pos.qty); add_raw(pos.avg_entry_price); add_raw(pos.market_value)
    return values


def _theses_numbers(thesis: str) -> list[float]:
    out = []
    for match in _NUMBER_RE.finditer(thesis):
        try:
            out.append(float(match.group(1).replace(",", "")))
        except ValueError:
            continue
    return out


def _grounded(thesis: str, allowed: list[float]) -> bool:
    for number in _theses_numbers(thesis):
        if not any(abs(number - a) <= max(0.01, 0.01 * abs(a)) for a in allowed):
            return False
    return True


def validate_decision(raw: dict, packet: DecisionPacket) -> Decision:
    """Validate a parsed model reply against the packet. Pure - no I/O."""
    if set(raw.keys()) - ALLOWED_KEYS:
        return _rejected("schema:unknown_keys")
    if "action" not in raw or "confidence" not in raw:
        return _rejected("schema:missing_required")

    action = raw.get("action")
    if action not in ACTIONS:
        return _rejected("schema:bad_action")

    confidence_raw = raw.get("confidence")
    if not _is_number(confidence_raw):
        return _rejected("schema:bad_confidence")
    confidence = float(confidence_raw)
    if not (0.0 <= confidence <= 1.0):
        return _rejected("confidence:out_of_range", confidence=confidence)

    symbol = raw.get("symbol")
    strategy = raw.get("strategy")
    parameter_set = raw.get("parameter_set")
    if parameter_set is not None and not isinstance(parameter_set, str):
        return _rejected("schema:bad_parameter_set", confidence)
    thesis = raw.get("thesis", "")
    evidence_raw = raw.get("evidence", [])

    if symbol is not None and not isinstance(symbol, str):
        return _rejected("schema:bad_symbol", confidence)
    if strategy is not None and not isinstance(strategy, str):
        return _rejected("schema:bad_strategy", confidence)
    if not isinstance(thesis, str):
        return _rejected("schema:bad_thesis", confidence)
    if not isinstance(evidence_raw, list) or not all(isinstance(e, str) for e in evidence_raw):
        return _rejected("schema:bad_evidence", confidence)
    evidence = tuple(dict.fromkeys(evidence_raw))  # de-dupe, preserve order

    allowed_evidence = set(evidence_ids(packet))
    if any(e not in allowed_evidence for e in evidence):
        return _rejected("evidence:unknown_id", confidence)

    if action in (ACTION_ENTER, ACTION_EXIT, ACTION_HOLD):
        if not symbol:
            return _rejected("schema:missing_symbol", confidence)
        if len(thesis.strip()) < MIN_THESIS_LEN:
            return _rejected("thesis:too_short", confidence)
        if not _grounded(thesis, _allowed_numbers(packet, confidence)):
            return _rejected("grounding:ungrounded_number", confidence)

    if action == ACTION_ENTER:
        candidate_symbols = {c.symbol for c in packet.candidates}
        if symbol not in candidate_symbols:
            return _rejected("allowlist:not_a_candidate", confidence)
        if not strategy:
            return _rejected("schema:missing_strategy", confidence)
        approved = {
            c.strategy for c in packet.strategy_cards if c.enabled and c.symbol == symbol
        }
        if strategy not in approved:
            return _rejected("allowlist:strategy_not_approved", confidence)
        if parameter_set:
            proven = any(
                c.enabled and c.strategy == strategy and c.symbol == symbol and c.label == parameter_set
                for c in packet.parameter_cards
            )
            if not proven:
                return _rejected("allowlist:parameter_not_proven", confidence)
        regime_allowed = packet.regime_allowed.get(symbol) if packet.regime_allowed else None
        if regime_allowed is not None and strategy not in regime_allowed:
            return _rejected("allowlist:regime_restricted", confidence)
        if len(evidence) < MIN_ENTER_EVIDENCE:
            return _rejected("evidence:too_few_for_enter", confidence)
        if confidence < MIN_ENTER_CONFIDENCE:
            return _rejected("confidence:below_enter_threshold", confidence)

    if action in (ACTION_EXIT, ACTION_HOLD):
        held = set()
        if packet.account is not None:
            held = {p.symbol for p in packet.account.positions}
        known = held | set(packet.snapshots) | {c.symbol for c in packet.candidates}
        if symbol not in known:
            return _rejected("allowlist:unknown_symbol", confidence)

    if action == ACTION_NO_TRADE:
        symbol = None
        strategy = None

    return Decision(
        action=action,
        symbol=symbol,
        strategy=strategy,
        confidence=confidence,
        thesis=thesis,
        evidence=evidence,
        accepted=True,
        rejection_reason=None,
        parameter_set=parameter_set if action == ACTION_ENTER else None,
    )


def decide(packet: DecisionPacket, client) -> Decision:
    """One fail-closed AI decision. Never raises for model/parse problems:
    every failure returns NO_TRADE with accepted=False."""
    has_positions = packet.account is not None and packet.account.position_count > 0
    if not packet.candidates and not has_positions:
        return Decision(
            action=ACTION_NO_TRADE,
            symbol=None,
            strategy=None,
            confidence=0.0,
            thesis="",
            evidence=(),
            accepted=True,
            rejection_reason="no_candidates",
        )

    try:
        text = client.complete(SYSTEM_PROMPT, build_user_prompt(packet))
    except LLMUnavailable as exc:
        return _rejected(f"llm_unavailable:{exc}")
    except Exception as exc:  # any other client bug must also fail closed
        return _rejected(f"llm_error:{type(exc).__name__}")

    try:
        raw = _parse_model_json(text)
    except (ValueError, TypeError):
        return _rejected("parse:invalid_json")

    return validate_decision(raw, packet)

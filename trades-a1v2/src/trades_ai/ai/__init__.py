"""AI decision layer (Phase 2): proposes trades, never executes them.

Flow: tools packet -> LLM (structured JSON) -> strict validation
(schema / allowlist / evidence / grounding / confidence) -> Decision.
Any failure anywhere in the model path becomes a fail-closed NO_TRADE.
Execution remains with the deterministic risk manager + broker (Phase 3+
wiring); this package has no broker imports and no order placement.
"""

from trades_ai.ai.client import LLMClient, LLMUnavailable, llm_client_from_settings
from trades_ai.ai.decision import (
    ACTION_ENTER,
    ACTION_EXIT,
    ACTION_HOLD,
    ACTION_NO_TRADE,
    Decision,
    decide,
    validate_decision,
)
from trades_ai.ai.prompt import (
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    DecisionPacket,
    build_user_prompt,
    evidence_ids,
)
from trades_ai.ai.shadow import build_shadow_packet, run_shadow_cycle
from trades_ai.ai.execution import run_paper_cycle
from trades_ai.ai.eval import (
    EvalReport,
    HypotheticalOutcome,
    blended_baseline_expectancy,
    build_eval_report,
    evaluate_decisions,
    gate_verdict,
)
from trades_ai.ai.review import Finding, Proposal, WeeklyReview, build_weekly_review
from trades_ai.ai.golive import GateCheck, GoLiveReport, ai_paper_fills, build_golive_report, evaluate_go_live

__all__ = [
    "ACTION_ENTER",
    "ACTION_EXIT",
    "ACTION_HOLD",
    "ACTION_NO_TRADE",
    "Decision",
    "DecisionPacket",
    "EvalReport",
    "Finding",
    "GateCheck",
    "GoLiveReport",
    "HypotheticalOutcome",
    "Proposal",
    "WeeklyReview",
    "LLMClient",
    "LLMUnavailable",
    "PROMPT_VERSION",
    "SYSTEM_PROMPT",
    "build_shadow_packet",
    "ai_paper_fills",
    "blended_baseline_expectancy",
    "build_eval_report",
    "build_golive_report",
    "build_weekly_review",
    "build_user_prompt",
    "decide",
    "evaluate_decisions",
    "evaluate_go_live",
    "gate_verdict",
    "evidence_ids",
    "llm_client_from_settings",
    "run_paper_cycle",
    "run_shadow_cycle",
    "validate_decision",
]

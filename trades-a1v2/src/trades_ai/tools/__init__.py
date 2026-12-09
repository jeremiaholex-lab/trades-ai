"""Deterministic tool layer (Phase 1): facts in, no decisions out.

Every tool here is pure/deterministic at its core (same inputs -> same
outputs, point-in-time filtered) with a thin live adapter over v1 modules.
The AI decision layer (Phase 2) will consume these; nothing in this package
places orders, sees broker keys for writing, or talks to an LLM.
"""

from trades_ai.tools.account_state import AccountState, PositionInfo, build_account_state
from trades_ai.tools.journal_stats import JournalStats, StatBlock, compute_stats, stats_from_journal
from trades_ai.tools.market_snapshot import (
    REGIME_HIGH_VOL,
    REGIME_RANGE,
    REGIME_TREND_DOWN,
    REGIME_TREND_UP,
    REGIME_UNKNOWN,
    MarketSnapshot,
    classify_regime,
    compute_snapshot,
    snapshot_for_symbol,
)
from trades_ai.tools.news_digest import (
    DigestHeadline,
    NewsDigest,
    digest_from_feed,
    digest_headlines,
)
from trades_ai.tools.scanner import Candidate, ScanEntry, rank_candidates, scan_universe
from trades_ai.tools.strategy_cards import (
    StrategyCard,
    approved_menu,
    card_from_metrics,
    compute_cards,
    load_baseline_cards,
)

__all__ = [
    "REGIME_HIGH_VOL",
    "REGIME_RANGE",
    "REGIME_TREND_DOWN",
    "REGIME_TREND_UP",
    "REGIME_UNKNOWN",
    "AccountState",
    "Candidate",
    "DigestHeadline",
    "JournalStats",
    "MarketSnapshot",
    "NewsDigest",
    "PositionInfo",
    "ScanEntry",
    "StatBlock",
    "StrategyCard",
    "approved_menu",
    "build_account_state",
    "card_from_metrics",
    "classify_regime",
    "compute_cards",
    "compute_snapshot",
    "compute_stats",
    "digest_from_feed",
    "digest_headlines",
    "load_baseline_cards",
    "rank_candidates",
    "scan_universe",
    "snapshot_for_symbol",
    "stats_from_journal",
]

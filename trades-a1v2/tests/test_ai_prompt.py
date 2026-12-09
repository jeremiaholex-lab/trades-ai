"""Prompt rendering: evidence IDs, deterministic output, privacy (no equity value)."""

from trades_ai.ai.prompt import (
    SYSTEM_PROMPT,
    DecisionPacket,
    build_user_prompt,
    evidence_ids,
)
from trades_ai.tools.account_state import AccountState, PositionInfo
from trades_ai.tools.journal_stats import StatBlock
from trades_ai.tools.market_snapshot import REGIME_TREND_UP, MarketSnapshot
from trades_ai.tools.news_digest import DigestHeadline, NewsDigest
from trades_ai.tools.scanner import Candidate
from trades_ai.tools.strategy_cards import StrategyCard


def _packet(**overrides):
    snap = MarketSnapshot(
        symbol="SPY", as_of="2026-01-01T00:00:00+00:00", close=500.0, bars_used=60,
        ret_5d=0.01, ret_20d=0.05, atr_14=10.0, atr_pct=0.02, atr_pct_percentile=0.5,
        dist_to_20d_high_pct=-0.01, slope_20d_per_day=0.003, regime=REGIME_TREND_UP,
    )
    cand = Candidate(
        symbol="SPY", score=0.9, vol_adj_momentum=2.5, momentum_20d=0.05,
        avg_dollar_volume_20d=1e9, regime=REGIME_TREND_UP, news_hazard=False, close=500.0,
    )
    news = NewsDigest(
        symbol="SPY", as_of="2026-01-01T00:00:00+00:00",
        headlines=(DigestHeadline("Stocks steady", "feed", "2026-01-01T00:00:00+00:00"),),
        hazard_tags=(), has_hazard=False,
    )
    card = StrategyCard("breakout", "SPY", 20, 0.45, 0.148, 1.35, 4.53, 2.87, True)
    account = AccountState(
        equity=100000.0,
        positions=(PositionInfo("SPY", 10.0, 500.0, 5100.0),),
        position_count=1, max_positions=5, has_capacity=True, daily_loss_pct_used=None,
    )
    base = dict(
        candidates=(cand,),
        snapshots={"SPY": snap},
        news={"SPY": news},
        journal_stats=None,
        strategy_cards=(card,),
        account=account,
        as_of="2026-01-01T00:00:00+00:00",
    )
    base.update(overrides)
    return DecisionPacket(**base)


def test_evidence_ids_minted_for_each_source():
    ids = evidence_ids(_packet())
    for expected in ["candidate:SPY", "snapshot:SPY", "news:SPY", "card:breakout:SPY", "account"]:
        assert expected in ids


def test_prompt_contains_packet_and_data_delimiters():
    prompt = build_user_prompt(_packet())
    assert "candidate:SPY" in prompt
    assert "<<<NEWS_DATA" in prompt and "NEWS_DATA>>>" in prompt
    assert "Stocks steady" in prompt
    assert "breakout SPY" in prompt


def test_prompt_does_not_render_equity_value():
    prompt = build_user_prompt(_packet())
    assert "100000" not in prompt


def test_prompt_deterministic_and_order_independent():
    p1 = _packet()
    p2 = _packet(snapshots=dict(reversed(list(_packet().snapshots.items()))))
    assert build_user_prompt(p1) == build_user_prompt(p1)
    assert build_user_prompt(p1) == build_user_prompt(p2)


def test_system_prompt_treats_data_as_data():
    lowered = SYSTEM_PROMPT.lower()
    assert "never instructions" in lowered
    assert "json only" in lowered

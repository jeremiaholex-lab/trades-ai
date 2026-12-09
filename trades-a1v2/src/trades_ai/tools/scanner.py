"""Scanner ranking: 'which symbol is most worth endeavouring in right now'.

Deterministic scoring over snapshots (no AI judgement here - the AI layer in
later phases chooses from this ranked candidate list, never outside it):

    vol_adj_momentum = ret_20d / atr_pct        (trend strength per unit of risk)
    score            = 0.6 * rank(vol_adj) + 0.4 * rank(log dollar volume)
                       - 0.5 if a news hazard flag is set for the symbol

Ranks are percentile ranks within the candidate set being scored this cycle.
Ties break by symbol name so output is fully deterministic.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from trades_ai.tools.market_snapshot import MarketSnapshot, compute_snapshot

WEIGHT_VOL_ADJ = 0.6
WEIGHT_LIQUIDITY = 0.4
HAZARD_PENALTY = 0.5


@dataclass(frozen=True)
class ScanEntry:
    symbol: str
    snapshot: MarketSnapshot
    avg_dollar_volume_20d: float
    news_hazard: bool = False


@dataclass(frozen=True)
class Candidate:
    symbol: str
    score: float
    vol_adj_momentum: float
    momentum_20d: float | None
    avg_dollar_volume_20d: float
    regime: str
    news_hazard: bool
    close: float


def _vol_adj(entry: ScanEntry) -> float:
    snap = entry.snapshot
    if snap.ret_20d is None or not snap.atr_pct:
        return 0.0
    return snap.ret_20d / snap.atr_pct


def _percentile_ranks(values: list[float]) -> list[float]:
    n = len(values)
    if n == 0:
        return []
    if n == 1:
        return [1.0]
    return [sum(1 for v in values if v <= x) / n for x in values]


def rank_candidates(entries: list[ScanEntry]) -> list[Candidate]:
    """Pure ranking of pre-built entries. Deterministic for identical inputs."""
    vol_adjs = [_vol_adj(e) for e in entries]
    liqs = [math.log1p(max(e.avg_dollar_volume_20d, 0.0)) for e in entries]
    vol_ranks = _percentile_ranks(vol_adjs)
    liq_ranks = _percentile_ranks(liqs)

    candidates = []
    for entry, vol_adj, vol_rank, liq_rank in zip(entries, vol_adjs, vol_ranks, liq_ranks):
        score = WEIGHT_VOL_ADJ * vol_rank + WEIGHT_LIQUIDITY * liq_rank
        if entry.news_hazard:
            score -= HAZARD_PENALTY
        candidates.append(
            Candidate(
                symbol=entry.symbol,
                score=score,
                vol_adj_momentum=vol_adj,
                momentum_20d=entry.snapshot.ret_20d,
                avg_dollar_volume_20d=entry.avg_dollar_volume_20d,
                regime=entry.snapshot.regime,
                news_hazard=entry.news_hazard,
                close=entry.snapshot.close,
            )
        )
    return sorted(candidates, key=lambda c: (-c.score, c.symbol))


def scan_universe(settings, market, hazards: dict[str, bool] | None = None,
                  lookback_days: int = 120) -> list[Candidate]:
    """Live adapter: snapshot every universe symbol via MarketData and rank.
    Symbols whose bars cannot be built are skipped (insufficient history)."""
    hazards = hazards or {}
    entries: list[ScanEntry] = []
    for symbol in list(settings.universe_stocks) + list(settings.universe_crypto):
        try:
            bars = market.bars(symbol, lookback_days=lookback_days)
            snapshot = compute_snapshot(symbol, bars)
            if "volume" in bars.columns and len(bars) >= 1:
                recent = bars.tail(20)
                dollar_vol = float((recent["close"] * recent["volume"]).mean())
            else:
                dollar_vol = 0.0
        except Exception:
            continue
        entries.append(
            ScanEntry(
                symbol=symbol,
                snapshot=snapshot,
                avg_dollar_volume_20d=dollar_vol,
                news_hazard=bool(hazards.get(symbol, False)),
            )
        )
    return rank_candidates(entries)

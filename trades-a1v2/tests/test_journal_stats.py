"""Journal stats: grouping, win definition, point-in-time, live journal adapter."""

import math

from trades_ai.journal.trade_log import Event, Journal
from trades_ai.tools.journal_stats import compute_stats, stats_from_journal


def _ev(ts, symbol, pnl, strategy="breakout", kind="order_filled", regime=None):
    payload = {"pnl": pnl, "strategy": strategy}
    if regime:
        payload["regime"] = regime
    return Event(id=0, ts=ts, kind=kind, symbol=symbol, payload=payload, reason="")


def _events():
    return [
        _ev("2026-01-01T00:00:00+00:00", "SPY", 100.0, regime="TREND_UP"),
        _ev("2026-01-02T00:00:00+00:00", "SPY", -50.0),
        _ev("2026-01-03T00:00:00+00:00", "SPY", 0.0),  # breakeven counts as loss
        _ev("2026-01-04T00:00:00+00:00", "BTC/USD", 200.0, strategy="crypto_momentum"),
        _ev("2026-01-05T00:00:00+00:00", "SPY", 999.0, kind="signal"),  # ignored: not a fill
    ]


def test_overall_and_groups():
    stats = compute_stats(_events())
    assert stats.overall.trades == 4
    assert stats.overall.wins == 2
    assert stats.overall.losses == 2
    assert stats.overall.win_rate == 0.5
    assert stats.overall.total_pnl == 250.0
    assert stats.overall.avg_pnl == 62.5
    assert stats.overall.profit_factor == 6.0  # 300 / 50

    assert stats.by_symbol["SPY"].trades == 3
    assert stats.by_symbol["SPY"].win_rate == 1 / 3
    assert stats.by_strategy["breakout"].trades == 3
    assert stats.by_strategy["crypto_momentum"].total_pnl == 200.0
    assert stats.by_strategy_regime[("breakout", "TREND_UP")].trades == 1


def test_point_in_time_excludes_future_fills():
    stats = compute_stats(_events(), as_of="2026-01-02T12:00:00+00:00")
    assert stats.overall.trades == 2
    assert stats.overall.total_pnl == 50.0


def test_all_wins_profit_factor_infinite():
    stats = compute_stats([_ev("2026-01-01T00:00:00+00:00", "SPY", 10.0)])
    assert math.isinf(stats.overall.profit_factor)


def test_empty_events_zero_block():
    stats = compute_stats([])
    assert stats.overall.trades == 0
    assert stats.overall.win_rate == 0.0
    assert stats.overall.profit_factor == 0.0


def test_stats_from_real_journal(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    journal.record("order_filled", "SPY", {"pnl": 25.0, "strategy": "breakout"})
    journal.record("order_filled", "SPY", {"pnl": -25.0, "strategy": "breakout"})
    journal.record("heartbeat", "", {})
    stats = stats_from_journal(journal)
    assert stats.overall.trades == 2
    assert stats.overall.total_pnl == 0.0
    journal.close()


def test_deterministic():
    assert compute_stats(_events()) == compute_stats(_events())

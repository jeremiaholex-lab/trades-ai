"""Strategy cards: BASELINE.md parsing, menu gating, engine adapter."""

from pathlib import Path

import pandas as pd
import pytest

from trades_ai.backtest.metrics import Metrics
from trades_ai.config import Settings
from trades_ai.tools.strategy_cards import (
    approved_menu,
    card_from_metrics,
    compute_cards,
    load_baseline_cards,
)

BASELINE = Path(__file__).resolve().parents[1] / "BASELINE.md"


def test_load_baseline_cards_parses_phase0_table():
    cards = load_baseline_cards(BASELINE)
    assert len(cards) == 6
    by_key = {(c.strategy, c.symbol): c for c in cards}

    spy = by_key[("breakout", "SPY")]
    assert spy.trades == 20
    assert spy.win_rate == pytest.approx(0.450)
    assert spy.expectancy_r == pytest.approx(0.148)
    assert spy.profit_factor == pytest.approx(1.35)
    assert spy.enabled is True

    pullback = by_key[("pullback", "SPY")]
    assert pullback.enabled is False
    assert pullback.expectancy_r < 0

    btc = by_key[("crypto_momentum", "BTC/USD")]
    assert btc.trades == 22
    assert btc.win_rate == pytest.approx(0.364)


def test_approved_menu_excludes_disabled():
    menu = approved_menu(load_baseline_cards(BASELINE))
    keys = {(c.strategy, c.symbol) for c in menu}
    assert len(menu) == 5
    assert ("pullback", "SPY") not in keys
    assert ("breakout", "SPY") in keys
    assert ("crypto_momentum", "ETH/USD") in keys


def test_load_twice_deterministic():
    assert load_baseline_cards(BASELINE) == load_baseline_cards(BASELINE)


def _metrics(**overrides):
    base = dict(
        trades=20,
        win_rate=0.45,
        avg_win=100.0,
        avg_loss=-50.0,
        expectancy_usd=10.0,
        expectancy_r=0.15,
        profit_factor=1.35,
        max_drawdown_pct=4.5,
        total_return_pct=2.9,
    )
    base.update(overrides)
    return Metrics(**base)


def test_card_from_metrics_gate():
    good = card_from_metrics("breakout", "SPY", _metrics())
    assert good.enabled is True
    bad_expectancy = card_from_metrics("pullback", "SPY", _metrics(expectancy_r=-0.1))
    assert bad_expectancy.enabled is False
    bad_drawdown = card_from_metrics("breakout", "SPY", _metrics(max_drawdown_pct=30.0))
    assert bad_drawdown.enabled is False


def _uptrend_bars():
    closes = [100 * (1.004 ** i) for i in range(120)]
    idx = pd.date_range("2026-01-01", periods=len(closes), freq="D", tz="UTC")
    return pd.DataFrame(
        {
            "open": closes,
            "high": [c * 1.005 for c in closes],
            "low": [c * 0.995 for c in closes],
            "close": closes,
            "volume": [1000.0] * len(closes),
        },
        index=idx,
    )


def test_compute_cards_with_fake_bars_provider():
    settings = Settings()
    cards = compute_cards(
        settings,
        [("breakout", "SPY")],
        bars_provider=lambda symbol: _uptrend_bars(),
    )
    assert len(cards) == 1
    card = cards[0]
    assert card.strategy == "breakout" and card.symbol == "SPY"
    assert card.trades >= 0
    # enabled must follow the gate definition for whatever the replay produced
    assert card.enabled == (card.trades >= 1 and card.expectancy_r > 0 and card.max_drawdown_pct < 25.0)

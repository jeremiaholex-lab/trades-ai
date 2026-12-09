"""Strategy cards: each strategy's proven track record, as facts.

Two sources, both deterministic:
  * load_baseline_cards parses the recorded BASELINE.md table (the control
    metrics frozen in Phase 0) - no network, no keys, fully reproducible.
  * compute_cards re-runs the backtest engine over bars (live adapter;
    tests inject a fake bars provider so they never touch the network).

A card is "enabled" exactly when the v1 gate passes (is_enabled in
backtest/metrics.py: trades >= 1, expectancy_R > 0, max drawdown < 25%).
The approved menu for later AI phases is approved_menu(cards) - enabled
cards only. There is no path in this module for an unproven strategy to
enter the menu.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from trades_ai.backtest.metrics import is_enabled

STRATEGY_CLASSES = ("breakout", "pullback", "crypto_momentum")


@dataclass(frozen=True)
class StrategyCard:
    strategy: str
    symbol: str
    trades: int
    win_rate: float
    expectancy_r: float
    profit_factor: float
    max_drawdown_pct: float
    total_return_pct: float
    enabled: bool


def card_from_metrics(strategy: str, symbol: str, metrics) -> StrategyCard:
    return StrategyCard(
        strategy=strategy,
        symbol=symbol,
        trades=int(metrics.trades),
        win_rate=float(metrics.win_rate),
        expectancy_r=float(metrics.expectancy_r),
        profit_factor=float(metrics.profit_factor),
        max_drawdown_pct=float(metrics.max_drawdown_pct),
        total_return_pct=float(metrics.total_return_pct),
        enabled=bool(is_enabled(metrics)),
    )


def _num(cell: str) -> float:
    cleaned = (
        cell.strip()
        .replace("*", "")
        .replace("%", "")
        .replace(",", "")
        .replace("−", "-")
        .strip()
    )
    return float(cleaned)


def load_baseline_cards(path: str | Path = "BASELINE.md") -> list[StrategyCard]:
    """Parse the markdown metrics table in BASELINE.md (Phase 0 control data)."""
    cards: list[StrategyCard] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 9 or cells[0] in ("Strategy", "---") or set(cells[0]) <= {"-", " "}:
            continue
        try:
            card = StrategyCard(
                strategy=cells[0],
                symbol=cells[1],
                trades=int(float(cells[2])),
                win_rate=_num(cells[3]) / 100.0,
                expectancy_r=_num(cells[4]),
                profit_factor=_num(cells[5]),
                max_drawdown_pct=_num(cells[6]),
                total_return_pct=_num(cells[7]),
                enabled=cells[8].replace("*", "").strip().lower() == "yes",
            )
        except (ValueError, IndexError):
            continue
        cards.append(card)
    return cards


def approved_menu(cards) -> tuple[StrategyCard, ...]:
    """The only strategies later phases may select: gate-passing cards only."""
    return tuple(c for c in cards if c.enabled)


def _build_strategy(name: str, settings):
    from trades_ai.strategies.breakout import BreakoutStrategy
    from trades_ai.strategies.crypto_momentum import CryptoMomentumStrategy
    from trades_ai.strategies.pullback import PullbackStrategy

    classes = {
        "breakout": BreakoutStrategy,
        "pullback": PullbackStrategy,
        "crypto_momentum": CryptoMomentumStrategy,
    }
    cls = classes[name]
    cfg = settings.strategy_config(name)
    accepted = set(getattr(cls.__init__, "__code__").co_varnames[1:])
    kwargs = {k: v for k, v in cfg.items() if k != "enabled" and k in accepted}
    return cls(**kwargs)


def compute_cards(settings, specs, years: float = 3.0, market=None, bars_provider=None) -> list[StrategyCard]:
    """Live adapter: replay (strategy, symbol) specs through the backtest
    engine. bars_provider(symbol) -> DataFrame overrides market fetching
    (used by tests to stay off the network)."""
    from trades_ai.backtest.engine import run_backtest

    cards: list[StrategyCard] = []
    for strategy_name, symbol in specs:
        if bars_provider is not None:
            bars = bars_provider(symbol)
        else:
            bars = market.bars(symbol, lookback_days=int(years * 365))
        strategy = _build_strategy(strategy_name, settings)
        result = run_backtest(bars, strategy, settings, symbol)
        cards.append(card_from_metrics(strategy_name, symbol, result.metrics))
    return cards

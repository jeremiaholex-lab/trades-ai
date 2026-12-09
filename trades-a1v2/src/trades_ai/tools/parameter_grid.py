"""Parameter grid: the only parameter sets the AI may ever select (Phase 6).

Grid = lookback {20, 55} x atr_stop_mult {1.5, 2.0, 2.5} for the menu
strategies (breakout, crypto_momentum). A set is "proven" for a symbol only
when its full-period backtest passes the same gate as v1 strategies
(is_enabled: trades >= 1, expectancy_R > 0, max drawdown < 25%) - see
PARAMETER_GRID.md for the recorded Phase 6 backtest run. Regime-segmented
expectancy (by the snapshot regime at each trade's signal bar) is reported
as context for per-regime selection; segment samples are small, so the
hard gate is the overall card, never a single segment.

The AI may select a proven set per ENTER (decision parameter_set label);
it may never invent values outside this grid. Default (20, 2.0) is the
v1/v2 baseline configuration.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from trades_ai.backtest.metrics import is_enabled
from trades_ai.tools.market_snapshot import REGIME_UNKNOWN, compute_snapshot
from trades_ai.tools.strategy_cards import _build_strategy

DEFAULT_PARAMETERS_LABEL = "lookback20_atr2"


@dataclass(frozen=True)
class ParameterSet:
    lookback: int
    atr_stop_mult: float

    @property
    def label(self) -> str:
        mult = f"{self.atr_stop_mult:g}"
        return f"lookback{self.lookback}_atr{mult}"


GRID: tuple[ParameterSet, ...] = tuple(
    ParameterSet(lookback=lb, atr_stop_mult=mult)
    for lb in (20, 55)
    for mult in (1.5, 2.0, 2.5)
)
DEFAULT_PARAMETERS = ParameterSet(lookback=20, atr_stop_mult=2.0)

MENU_SPECS = (
    ("breakout", "SPY"),
    ("breakout", "QQQ"),
    ("breakout", "AAPL"),
    ("crypto_momentum", "BTC/USD"),
    ("crypto_momentum", "ETH/USD"),
)


@dataclass(frozen=True)
class ParameterCard:
    strategy: str
    symbol: str
    parameters: ParameterSet
    trades: int
    win_rate: float
    expectancy_r: float
    profit_factor: float
    max_drawdown_pct: float
    total_return_pct: float
    enabled: bool
    # regime -> (trades, expectancy_r) segmented at each trade's signal bar
    regime_stats: dict = field(default_factory=dict)

    @property
    def label(self) -> str:
        return self.parameters.label


def apply_parameters(strategy, parameters: ParameterSet):
    """Override a freshly built strategy's tuned attributes (in place)."""
    if hasattr(strategy, "lookback"):
        strategy.lookback = parameters.lookback
    if hasattr(strategy, "atr_stop_mult"):
        strategy.atr_stop_mult = parameters.atr_stop_mult
    return strategy


def find_parameter_card(cards, strategy: str, symbol: str, label: str) -> ParameterCard | None:
    for card in cards or ():
        if card.strategy == strategy and card.symbol == symbol and card.label == label:
            return card
    return None


def approved_parameter_cards(cards) -> tuple[ParameterCard, ...]:
    """Gate-passing parameter cards only - the AI-selectable menu."""
    return tuple(c for c in (cards or ()) if c.enabled)


def approved_parameter_sets(cards, strategy: str, symbol: str) -> tuple[ParameterSet, ...]:
    return tuple(
        c.parameters for c in approved_parameter_cards(cards)
        if c.strategy == strategy and c.symbol == symbol
    )


def segment_trades_by_regime(bars, trades, symbol: str) -> dict[str, tuple[int, float]]:
    """Expectancy per regime at each trade's signal bar (the last closed
    bar before the fill bar). Point-in-time: snapshot as of just before the
    fill bar's timestamp, so the fill bar itself never leaks in."""
    grouped: dict[str, list[float]] = {}
    for trade in trades or []:
        try:
            as_of = trade.entry_ts - _ONE_MS
            regime = compute_snapshot(symbol, bars, as_of=as_of).regime
        except Exception:
            regime = REGIME_UNKNOWN
        grouped.setdefault(regime, []).append(float(trade.r_multiple))
    return {
        regime: (len(rs), sum(rs) / len(rs)) for regime, rs in sorted(grouped.items()) if rs
    }


import pandas as pd  # noqa: E402  (used for the timedelta above)

_ONE_MS = pd.Timedelta(milliseconds=1)


def compute_parameter_cards(settings, specs=MENU_SPECS, grid=GRID, years: float = 3.0,
                            market=None, bars_provider=None) -> list[ParameterCard]:
    """Backtest every (strategy, symbol, parameter set) cell. Live adapter;
    tests inject bars_provider to stay off the network."""
    from trades_ai.backtest.engine import run_backtest

    bars_cache: dict[str, object] = {}

    def bars_for(symbol):
        if symbol not in bars_cache:
            if bars_provider is not None:
                bars_cache[symbol] = bars_provider(symbol)
            else:
                bars_cache[symbol] = market.bars(symbol, lookback_days=int(years * 365))
        return bars_cache[symbol]

    cards: list[ParameterCard] = []
    for strategy_name, symbol in specs:
        bars = bars_for(symbol)
        for params in grid:
            strategy = apply_parameters(_build_strategy(strategy_name, settings), params)
            result = run_backtest(bars, strategy, settings, symbol)
            m = result.metrics
            cards.append(
                ParameterCard(
                    strategy=strategy_name,
                    symbol=symbol,
                    parameters=params,
                    trades=int(m.trades),
                    win_rate=float(m.win_rate),
                    expectancy_r=float(m.expectancy_r),
                    profit_factor=float(m.profit_factor),
                    max_drawdown_pct=float(m.max_drawdown_pct),
                    total_return_pct=float(m.total_return_pct),
                    enabled=bool(is_enabled(m)),
                    regime_stats=segment_trades_by_regime(bars, result.trades, symbol),
                )
            )
    return cards


_SEGMENT_RE = re.compile(r"([A-Z_]+)\s+([+-]?\d+\.\d+)\s*\(n=(\d+)\)")


def _parse_segment_cell(cell: str) -> dict[str, tuple[int, float]]:
    out = {}
    for regime, expectancy, trades in _SEGMENT_RE.findall(cell or ""):
        out[regime] = (int(trades), float(expectancy))
    return out


def _num(cell: str) -> float:
    return float(cell.strip().replace("*", "").replace("%", "").replace(",", "").replace("−", "-").strip())


def load_parameter_grid(path: str | Path = "PARAMETER_GRID.md") -> list[ParameterCard]:
    """Parse the overall-results table in PARAMETER_GRID.md (Phase 6 run).
    Rows are identified by a 'lookback...' parameter-set cell."""
    cards: list[ParameterCard] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 12 or not cells[2].startswith("lookback"):
            continue
        try:
            label = cells[2]
            match = re.match(r"lookback(\d+)_atr([\d.]+)", label)
            if not match:
                continue
            params = ParameterSet(int(match.group(1)), float(match.group(2)))
            card = ParameterCard(
                strategy=cells[0],
                symbol=cells[1],
                parameters=params,
                trades=int(float(cells[5])),
                win_rate=_num(cells[6]) / 100.0,
                expectancy_r=_num(cells[7]),
                profit_factor=_num(cells[8]),
                max_drawdown_pct=_num(cells[9]),
                total_return_pct=_num(cells[10]),
                enabled=cells[11].replace("*", "").strip().lower() == "yes",
                regime_stats=_parse_segment_cell(cells[12]) if len(cells) > 12 else {},
            )
        except (ValueError, IndexError):
            continue
        cards.append(card)
    return cards

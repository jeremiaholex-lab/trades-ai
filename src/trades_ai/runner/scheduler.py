"""The runner: wake up, look at the market, decide, and place orders that pass risk.

Order of operations in every cycle is deliberate:
  halt check -> manage open stops -> (per symbol) signal -> advisor -> risk -> order.
Each stage that says no journals why, so the report can explain every decision.
"""

from __future__ import annotations

import time
import traceback
from datetime import datetime, timezone

from trades_ai.config import Settings
from trades_ai.strategies.breakout import BreakoutStrategy
from trades_ai.strategies.crypto_momentum import CryptoMomentumStrategy
from trades_ai.strategies.pullback import PullbackStrategy

STOCK_STRATEGIES = {"breakout": BreakoutStrategy, "pullback": PullbackStrategy}
CRYPTO_STRATEGIES = {"crypto_momentum": CryptoMomentumStrategy}
LOOKBACK_BARS = 120


class Runner:
    def __init__(self, settings: Settings, market, broker, risk, advisor, journal) -> None:
        self.settings = settings
        self.market = market
        self.broker = broker
        self.risk = risk
        self.advisor = advisor
        self.journal = journal

    # --- public API ----------------------------------------------------

    def cycle(self, now: datetime | None = None, dry_run: bool = False) -> list[str]:
        now = now or datetime.now(timezone.utc)
        actions: list[str] = []
        try:
            self._manage_crypto_stops(now, dry_run, actions)
            self._manage_exit_signals(now, dry_run, actions)

            equity = self.broker.account_equity()
            day_pnl = self.broker.day_pnl()
            if self.risk.daily_halt(day_pnl, equity):
                self.journal.record(
                    "risk_reject",
                    "-",
                    {"day_pnl": day_pnl, "equity": equity},
                    "daily loss limit reached: no new entries today",
                )
                actions.append(f"halted: day P&L {day_pnl:.2f} against {equity:.2f} equity")
                return actions

            market_open = self.broker.is_market_open()
            held = {p.symbol for p in self.broker.positions()}
            open_positions = len(held)

            if market_open:
                for symbol in self.settings.universe_stocks:
                    self._consider(symbol, STOCK_STRATEGIES, equity, open_positions, day_pnl, held, now, dry_run, actions)
            else:
                actions.append("stock market closed: stock signals skipped")

            for symbol in self.settings.universe_crypto:
                self._consider(symbol, CRYPTO_STRATEGIES, equity, open_positions, day_pnl, held, now, dry_run, actions)

        except Exception:
            self.journal.record("error", "-", {"traceback": traceback.format_exc()}, "cycle failed")
            actions.append("error: cycle failed, see journal")

        return actions

    def run_forever(self, sleep_seconds: int | None = None) -> None:
        interval = sleep_seconds or int(
            self.settings.schedule.get("stock_interval_minutes", 15) * 60
        )
        try:
            while True:
                started = time.time()
                self.cycle()
                elapsed = time.time() - started
                time.sleep(max(1.0, interval - elapsed))
        except KeyboardInterrupt:
            self.journal.record("report", "-", {}, "runner stopped by user")

    # --- internals -----------------------------------------------------

    def _consider(
        self,
        symbol: str,
        strategies: dict,
        equity: float,
        open_positions: int,
        day_pnl: float,
        held: set[str],
        now: datetime,
        dry_run: bool,
        actions: list[str],
    ) -> None:
        if symbol in held:
            return

        bars = self.market.bars(symbol, lookback_days=LOOKBACK_BARS)
        if len(bars) < 30:
            return

        for name, cls in strategies.items():
            if not self.settings.strategy_enabled(name):
                continue
            strategy = cls(**self._strategy_kwargs(name, cls))
            entries = strategy.entries(bars)
            if not bool(entries.iloc[-1]):
                continue

            price = float(bars["close"].iloc[-1])
            stop = float(strategy.stop_price(bars, len(bars) - 1))
            reason = f"{name}: entry signal on {bars.index[-1]} at {price}"

            self.journal.record("signal", symbol, {"strategy": name, "price": price, "stop": stop}, reason)
            actions.append(f"signal {symbol} {name} @ {price}")

            headlines = self._headlines(symbol)
            advice = self.advisor.review(symbol, headlines, reason)
            if not advice.allow:
                self.journal.record("veto", symbol, {"tags": advice.tags}, advice.reason)
                actions.append(f"veto {symbol}: {advice.reason}")
                return

            decision = self.risk.size(
                symbol=symbol,
                price=price,
                stop_price=stop,
                equity=equity,
                open_positions=open_positions,
                day_pnl=day_pnl,
                held_symbols=held,
            )
            if not decision.allowed:
                self.journal.record("risk_reject", symbol, {"price": price, "stop": stop}, decision.reason)
                actions.append(f"risk rejected {symbol}: {decision.reason}")
                return

            coid = f"{symbol.replace('/', '-')}-{now:%Y%m%d%H%M%S}-{name}"
            if self.journal.has_client_order_id(coid):
                actions.append(f"skipped {symbol}: order {coid} already submitted")
                return

            # Journal BEFORE submitting: a crash between the two must never
            # produce a second order on the next cycle.
            self.journal.record(
                "order_submitted",
                symbol,
                {"client_order_id": coid, "qty": decision.qty, "price": price, "stop_price": decision.stop_price},
                f"{name} entry: {decision.reason}",
            )
            if not dry_run:
                self.broker.submit_entry(symbol, decision.qty, decision.stop_price, coid)
            actions.append(
                f"{'would submit' if dry_run else 'submitted'} {symbol} qty={decision.qty} stop={decision.stop_price}"
            )
            return

    def _manage_exit_signals(self, now: datetime, dry_run: bool, actions: list[str]) -> None:
        """Close positions whose strategy says the move is over.

        Stops are a floor; this is the planned exit. Without it a winner would
        ride all the way back down into the stop.
        """
        for position in self.broker.positions():
            strategies = CRYPTO_STRATEGIES if "/" in position.symbol else STOCK_STRATEGIES
            for name, cls in strategies.items():
                if not self.settings.strategy_enabled(name):
                    continue
                bars = self.market.bars(position.symbol, lookback_days=LOOKBACK_BARS)
                if len(bars) < 30:
                    continue
                strategy = cls(**self._strategy_kwargs(name, cls))
                exits = strategy.exits(bars)
                if not bool(exits.iloc[-1]):
                    continue

                coid = f"{position.symbol.replace('/', '-')}-{now:%Y%m%d%H%M%S}-exit"
                if self.journal.has_client_order_id(coid):
                    continue
                self.journal.record(
                    "order_submitted",
                    position.symbol,
                    {"client_order_id": coid, "qty": position.qty, "exit": True},
                    f"{name} exit signal: close below the fast average",
                )
                if not dry_run:
                    self.broker.submit_exit(position.symbol, position.qty, coid)
                actions.append(
                    f"{'would exit' if dry_run else 'exited'} {position.symbol}: {name} exit signal"
                )
                break

    def _manage_crypto_stops(self, now: datetime, dry_run: bool, actions: list[str]) -> None:
        stops = self._stored_stops()
        for position in self.broker.positions():
            if "/" not in position.symbol:
                continue
            stop = stops.get(position.symbol)
            if stop is None:
                continue
            bars = self.market.bars(position.symbol, lookback_days=5)
            if len(bars) == 0:
                continue
            price = float(bars["close"].iloc[-1])
            if price > stop:
                continue
            coid = f"{position.symbol.replace('/', '-')}-{now:%Y%m%d%H%M%S}-stop"
            self.journal.record(
                "stop_exit",
                position.symbol,
                {"client_order_id": coid, "price": price, "stop": stop},
                f"price {price} at or below stop {stop}",
            )
            if not dry_run:
                self.broker.submit_exit(position.symbol, position.qty, coid)
            actions.append(f"{'would exit' if dry_run else 'exited'} {position.symbol} at stop {stop}")

    def _stored_stops(self) -> dict[str, float]:
        stops: dict[str, float] = {}
        for event in self.journal.events():
            if event.kind == "order_submitted":
                stop = event.payload.get("stop_price")
                if stop is not None:
                    stops[event.symbol] = float(stop)
            elif event.kind == "stop_exit":
                stops.pop(event.symbol, None)
        return stops

    def _headlines(self, symbol: str) -> list[str]:
        if not self.settings.advisor_enabled:
            return []
        try:
            from trades_ai.data.news import NewsFeed

            return NewsFeed(self.settings).headlines(symbol)
        except Exception:
            return []

    def _strategy_kwargs(self, name: str, cls) -> dict:
        cfg = self.settings.strategy_config(name)
        allowed = set(getattr(cls.__init__, "__code__").co_varnames[1:])
        return {k: v for k, v in cfg.items() if k != "enabled" and k in allowed}

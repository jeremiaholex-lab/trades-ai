"""The runner: wake up, look at the market, decide, and place orders that pass risk.

Order of operations in every cycle is deliberate:
  clock -> protect open positions -> planned exits -> reconcile fills
  -> (per symbol) signal -> advisor -> risk -> order.
Each stage that says no journals why, so the report can explain every decision.

Two rules dominate this file:
  * No position may sit without a stop. If one is found, the journal says so.
  * The daily loss limit and max open positions are checked against the state
    as it changes *during* the cycle, not as it looked at the start.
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
LOOKBACK_BARS = 120  # calendar days of history handed to the strategies


class Runner:
    def __init__(self, settings: Settings, market, broker, risk, advisor, journal, notifier=None,
                 ai_client=None, ai_feed=None) -> None:
        self.settings = settings
        self.market = market
        self.broker = broker
        self.risk = risk
        self.advisor = advisor
        self.journal = journal
        self.notifier = notifier
        # Phase 3 shadow mode: injected in tests; production constructs the
        # real LLM client from settings inside ai.shadow when shadow is on.
        self.ai_client = ai_client
        self.ai_feed = ai_feed

    # --- public API ----------------------------------------------------

    def cycle(self, now: datetime | None = None, dry_run: bool = False) -> list[str]:
        """One full pass. Always leaves a heartbeat, even when it bails early:
        a silent runner is indistinguishable from a dead one."""
        now = now or datetime.now(timezone.utc)
        actions = self._run_cycle(now, dry_run)
        try:
            self._run_ai_shadow(now, dry_run, actions)
        except Exception as exc:
            # Shadow mode is observational: it must never break the baseline
            # cycle, change its orders, or stop the heartbeat.
            self._error("-", exc, "ai shadow cycle failed")
        self._heartbeat(now, actions, dry_run)
        return actions

    def _run_ai_shadow(self, now: datetime, dry_run: bool, actions: list[str]) -> None:
        """AI layer after the baseline pass. shadow: log decisions only.
        paper (Phase 5): execute accepted ENTER/EXIT within risk bounds
        (see ai.execution). Baseline execution above is unchanged either way;
        this method's failures are caught by cycle() and cannot break it."""
        mode = getattr(self.settings, "ai_mode", "off")
        if mode == "shadow":
            from trades_ai.ai.shadow import run_shadow_cycle

            decision = run_shadow_cycle(
                settings=self.settings,
                market=self.market,
                journal=self.journal,
                broker=self.broker,
                client=self.ai_client,
                feed=self.ai_feed,
                now=now,
                dry_run=dry_run,
            )
            actions.append(
                f"ai_shadow {decision.action} {decision.symbol or '-'} accepted={str(decision.accepted).lower()}"
            )
            return

        if mode != "paper":
            return

        from trades_ai.ai.execution import run_paper_cycle

        decision, execution = run_paper_cycle(
            settings=self.settings,
            market=self.market,
            journal=self.journal,
            broker=self.broker,
            risk=self.risk,
            client=self.ai_client,
            feed=self.ai_feed,
            now=now,
            dry_run=dry_run,
        )
        symbol = decision.symbol or "-"
        status = execution.get("status")
        if status == "submitted" and execution.get("kind") == "entry":
            verb = "would submit" if dry_run else "submitted"
            actions.append(f"{verb} AI {symbol} qty={execution.get('qty')} stop={execution.get('stop_price')}")
        elif status == "submitted" and execution.get("kind") == "exit":
            verb = "would exit" if dry_run else "exited"
            actions.append(f"{verb} AI {symbol} qty={execution.get('qty')}")
        elif status == "failed":
            actions.append(f"order failed AI {symbol}: {execution.get('error_type') or execution.get('reason')}")
        elif status == "risk_rejected":
            actions.append(f"WARNING ai_paper risk rejected {symbol}: {execution.get('reason')}")
        else:
            accepted_str = str(decision.accepted).lower()
            suffix = f" rejected={decision.rejection_reason}" if not decision.accepted else ""
            actions.append(f"ai_paper {decision.action} {symbol} {status} accepted={accepted_str}{suffix}")

    def _heartbeat(self, now: datetime, actions: list[str], dry_run: bool) -> None:
        """Journal that the cycle ran, then buzz the phone if anything mattered.

        A dry run journals its heartbeat but never alerts: a rehearsal must not
        look like a trade on your phone.
        """
        reason = "dry run: cycle complete" if dry_run else "cycle complete"
        self.journal.record("heartbeat", "-", {"actions": len(actions), "dry_run": dry_run}, reason)

        if dry_run or self.notifier is None:
            return
        try:
            if not self.notifier.should_notify(actions):
                return
            text = self.notifier.format_cycle(actions, now.strftime("%Y-%m-%d %H:%M UTC"))
            if text:
                self.notifier.send(text)
        except Exception as exc:
            # An alert that fails must never take the cycle down with it, but it
            # must not vanish either.
            self._error("-", exc, "could not send the cycle alert")

    def _run_cycle(self, now: datetime, dry_run: bool) -> list[str]:
        actions: list[str] = []
        self._exited_this_cycle = set()

        try:
            market_open = self.broker.is_market_open()
        except Exception as exc:
            self._error("-", exc, "could not read the market clock")
            market_open = False
        if not market_open:
            actions.append("stock market closed: stock signals and exits skipped")

        # 1. Protection first. Never let a position sit naked because the rest
        #    of the cycle failed.
        self._check_protection(dry_run, actions)
        self._manage_crypto_stops(now, dry_run, actions)

        # 2. Planned exits and bookkeeping.
        self._manage_exit_signals(now, market_open, dry_run, actions)
        if not dry_run:
            self._reconcile_closed_positions(now, actions)

        # 3. New entries.
        try:
            equity = self.broker.account_equity()
            day_pnl = self.broker.day_pnl()
        except Exception as exc:
            self._error("-", exc, "could not read the account: no entries this cycle")
            return actions

        if self.risk.daily_halt(day_pnl, equity):
            self.journal.record(
                "risk_reject",
                "-",
                {"day_pnl": day_pnl, "equity": equity},
                "daily loss limit reached: no new entries today",
            )
            actions.append(f"halted: day P&L {day_pnl:.2f} against {equity:.2f} equity")
            return actions

        self._enter_positions(now, market_open, equity, day_pnl, dry_run, actions)
        return actions

    def run_forever(self, sleep_seconds: int | None = None) -> None:
        interval = sleep_seconds or int(
            min(
                self.settings.schedule.get("stock_interval_minutes", 15),
                self.settings.schedule.get("crypto_interval_minutes", 15),
            )
            * 60
        )
        try:
            while True:
                started = time.time()
                self.cycle()
                elapsed = time.time() - started
                time.sleep(max(1.0, interval - elapsed))
        except KeyboardInterrupt:
            self.journal.record("report", "-", {}, "runner stopped by user")

    # --- entries -------------------------------------------------------

    def _enter_positions(
        self, now: datetime, market_open: bool, equity: float, day_pnl: float, dry_run: bool, actions: list[str]
    ) -> None:
        held = {p.symbol for p in self.broker.positions()}
        available = self._available_cash(equity)
        state = {
            "held": held,
            "open_positions": len(held),
            "committed": 0.0,
            "cash": max(0.0, available),
        }

        if market_open:
            for symbol in self.settings.universe_stocks:
                self._consider_safely(symbol, STOCK_STRATEGIES, equity, day_pnl, now, dry_run, actions, state)

        for symbol in self.settings.universe_crypto:
            self._consider_safely(symbol, CRYPTO_STRATEGIES, equity, day_pnl, now, dry_run, actions, state)

    def _consider_safely(self, symbol, strategies, equity, day_pnl, now, dry_run, actions, state) -> None:
        try:
            self._consider(symbol, strategies, equity, day_pnl, now, dry_run, actions, state)
        except Exception as exc:
            # One broken symbol must never stop the others from being managed.
            self._error(symbol, exc, "symbol check failed")
            actions.append(f"error on {symbol}: {type(exc).__name__}")

    def _consider(
        self,
        symbol: str,
        strategies: dict,
        equity: float,
        day_pnl: float,
        now: datetime,
        dry_run: bool,
        actions: list[str],
        state: dict,
    ) -> None:
        if symbol in state["held"]:
            return

        bars = self._closed_bars(symbol, now)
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
                open_positions=state["open_positions"],
                day_pnl=day_pnl,
                held_symbols=state["held"],
                cash=state["cash"] - state["committed"],
            )
            if not decision.allowed:
                self.journal.record("risk_reject", symbol, {"price": price, "stop": stop}, decision.reason)
                actions.append(f"risk rejected {symbol}: {decision.reason}")
                return

            coid = self._entry_coid(symbol, name, bars.index[-1])
            if not dry_run and self.journal.has_client_order_id(coid):
                actions.append(f"skipped {symbol}: order {coid} already submitted")
                return
            if not dry_run and symbol in self.broker.open_order_symbols():
                actions.append(f"skipped {symbol}: an order for it is already working")
                return

            # A dry run must never poison the real stop book or the order dedup.
            recorded_coid = coid if not dry_run else f"DRYRUN-{coid}"

            # Journal BEFORE submitting: a crash between the two must never
            # produce a second order on the next cycle.
            self.journal.record(
                "order_submitted",
                symbol,
                {
                    "client_order_id": recorded_coid,
                    "qty": decision.qty,
                    "price": price,
                    "stop_price": decision.stop_price,
                    "strategy": name,
                    "dry_run": dry_run,
                },
                f"{name} entry{'' if not dry_run else ' (dry run)'}: {decision.reason}",
            )
            if not dry_run:
                try:
                    self.broker.submit_entry(symbol, decision.qty, decision.stop_price, coid)
                except Exception as exc:
                    self.journal.record(
                        "order_failed",
                        symbol,
                        {"client_order_id": coid},
                        f"entry rejected by broker: {type(exc).__name__}: {exc}",
                    )
                    actions.append(f"order failed for {symbol}: {type(exc).__name__}")
                    return

            # Count it immediately: a hot open must not become 8 positions.
            state["held"].add(symbol)
            state["open_positions"] += 1
            state["committed"] += decision.qty * price
            actions.append(
                f"{'would submit' if dry_run else 'submitted'} {symbol} qty={decision.qty} stop={decision.stop_price}"
            )
            return

    # --- protection ----------------------------------------------------

    def _check_protection(self, dry_run: bool, actions: list[str]) -> None:
        """A stock stop lives at the broker. Verify it is actually there."""
        try:
            positions = self.broker.positions()
            working = self.broker.open_order_symbols()
        except Exception as exc:
            self._error("-", exc, "could not verify protective orders")
            return

        for position in positions:
            if "/" in position.symbol:
                continue  # crypto stops are managed client-side below
            if position.symbol in working:
                continue
            self.journal.record(
                "stop_unprotected",
                position.symbol,
                {"qty": position.qty},
                "no working protective order found for this stock position",
            )
            actions.append(f"WARNING {position.symbol}: stock position has no working stop")

    def _manage_crypto_stops(self, now: datetime, dry_run: bool, actions: list[str]) -> None:
        entries = self._open_entries()
        try:
            positions = self.broker.positions()
        except Exception as exc:
            self._error("-", exc, "could not read positions for stop management")
            return

        for position in positions:
            if "/" not in position.symbol:
                continue
            entry = entries.get(position.symbol)
            if entry is None or entry.get("stop") is None:
                self.journal.record(
                    "stop_unprotected",
                    position.symbol,
                    {"qty": position.qty},
                    "crypto position has no recorded stop - it is unprotected",
                )
                actions.append(f"WARNING {position.symbol}: crypto position has no recorded stop")
                continue

            bars = self.market.bars(position.symbol, lookback_days=5)
            if len(bars) == 0:
                self.journal.record(
                    "stop_unprotected",
                    position.symbol,
                    {"stop": entry["stop"]},
                    "no price data: cannot evaluate the crypto stop",
                )
                actions.append(f"WARNING {position.symbol}: no price data to check the stop")
                continue

            stop = float(entry["stop"])
            price = float(bars["close"].iloc[-1])
            if price > stop:
                continue

            coid = self._exit_coid(position.symbol, entry, "stop")
            if self.journal.has_client_order_id(coid):
                continue
            self._journal_exit_order(position, coid, f"stop exit: price {price} at or below stop {stop}", dry_run)
            try:
                if not dry_run:
                    self.broker.submit_exit(position.symbol, position.qty, coid)
            except Exception as exc:
                self.journal.record(
                    "order_failed",
                    position.symbol,
                    {"client_order_id": coid},
                    f"stop exit rejected by broker: {type(exc).__name__}: {exc}",
                )
                actions.append(f"stop exit FAILED for {position.symbol}: still unprotected")
                continue

            # Journal the outcome only after it was actually sent.
            self.journal.record(
                "stop_exit",
                position.symbol,
                {"client_order_id": coid, "price": price, "stop": stop},
                f"price {price} at or below stop {stop}",
            )
            self._exited_this_cycle.add(position.symbol)
            actions.append(f"{'would exit' if dry_run else 'exited'} {position.symbol} at stop {stop}")

    def _manage_exit_signals(self, now: datetime, market_open: bool, dry_run: bool, actions: list[str]) -> None:
        """Close positions whose strategy says the move is over.

        Stops are a floor; this is the planned exit. Without it a winner would
        ride all the way back down into the stop.
        """
        entries = self._open_entries()
        try:
            positions = self.broker.positions()
        except Exception as exc:
            self._error("-", exc, "could not read positions for exit signals")
            return

        for position in positions:
            if position.symbol in self._exited_this_cycle:
                continue  # already sent an exit for it this cycle: never double-sell
            is_crypto = "/" in position.symbol
            if not is_crypto and not market_open:
                continue  # never submit a stock exit at 3am
            entry = entries.get(position.symbol, {})

            # Use the strategy that opened the position, not every strategy.
            name = entry.get("strategy") or self._default_strategy(position.symbol)
            cls = (CRYPTO_STRATEGIES if is_crypto else STOCK_STRATEGIES).get(name)
            if cls is None or not self.settings.strategy_enabled(name):
                continue

            try:
                bars = self._closed_bars(position.symbol, now)
                if len(bars) < 30:
                    continue
                strategy = cls(**self._strategy_kwargs(name, cls))
                selected_params = entry.get("parameters") or {}
                if selected_params:
                    accepted = set(getattr(cls.__init__, "__code__").co_varnames[1:])
                    for key, value in selected_params.items():
                        if key in accepted:
                            setattr(strategy, key, value)
                exits = strategy.exits(bars)
            except Exception as exc:
                self._error(position.symbol, exc, "could not evaluate the exit signal")
                continue
            if not bool(exits.iloc[-1]):
                continue

            coid = self._exit_coid(position.symbol, entry, "exit")
            if self.journal.has_client_order_id(coid):
                continue
            self._journal_exit_order(position, coid, f"{name} exit signal", dry_run)
            try:
                if not dry_run:
                    self.broker.submit_exit(position.symbol, position.qty, coid)
            except Exception as exc:
                self.journal.record(
                    "order_failed",
                    position.symbol,
                    {"client_order_id": coid},
                    f"exit rejected by broker: {type(exc).__name__}: {exc}",
                )
                actions.append(f"exit failed for {position.symbol}: {type(exc).__name__}")
                continue

            self._exited_this_cycle.add(position.symbol)
            actions.append(f"{'would exit' if dry_run else 'exited'} {position.symbol}: {name} exit signal")

    def _reconcile_closed_positions(self, now: datetime, actions: list[str]) -> None:
        """A position that vanished was closed at the broker (e.g. a stop leg).

        Without this the journal never learns a trade closed, the report shows
        no trades, and the go-live gate can never be counted.
        """
        try:
            held = {p.symbol for p in self.broker.positions()}
            working = self.broker.open_order_symbols()
        except Exception as exc:
            self._error("-", exc, "could not reconcile closed positions")
            return

        for symbol, entry in self._open_entries().items():
            if symbol in held or symbol in working:
                continue
            price = self._last_price(symbol)
            if price is None:
                continue
            self._record_fill(
                symbol, entry, price, entry.get("client_order_id"), "position closed at broker", estimated=True
            )
            actions.append(f"reconciled {symbol}: position closed at broker")

    def _journal_exit_order(self, position, coid: str, reason: str, dry_run: bool = False) -> None:
        """Register the exit's client order id so it can never be sent twice.

        A dry run must journal under a DRYRUN- id, exactly like an entry: the
        real id is the dedup key, so recording it here would make the next real
        cycle skip the exit and leave the position unprotected.
        """
        self.journal.record(
            "order_submitted",
            position.symbol,
            {
                "client_order_id": f"DRYRUN-{coid}" if dry_run else coid,
                "qty": position.qty,
                "exit": True,
                "dry_run": dry_run,
            },
            reason,
        )

    def _record_fill(
        self, symbol: str, entry: dict, exit_price: float, coid, reason: str, estimated: bool = False
    ) -> None:
        qty = float(entry.get("qty") or 0.0)
        entry_price = entry.get("price")
        pnl = None
        if entry_price is not None and qty:
            pnl = (exit_price - float(entry_price)) * qty
        self.journal.record(
            "order_filled",
            symbol,
            {
                "client_order_id": coid,
                "qty": qty,
                "entry": entry_price,
                "exit": exit_price,
                "pnl": pnl,
                "estimated": estimated,
            },
            reason,
        )

    # --- helpers -------------------------------------------------------

    def _open_entries(self) -> dict[str, dict]:
        """Entry orders with no recorded close: symbol -> entry details."""
        entries: dict[str, dict] = {}
        for event in self.journal.events():
            if (
                event.kind == "order_submitted"
                and not event.payload.get("exit")
                and not event.payload.get("dry_run")
            ):
                entry = {
                    "client_order_id": event.payload.get("client_order_id"),
                    "stop": event.payload.get("stop_price"),
                    "price": event.payload.get("price"),
                    "qty": event.payload.get("qty"),
                    "strategy": event.payload.get("strategy"),
                }
                # Phase 6: AI entries may carry selected parameters; planned
                # exit evaluation must use the same parameters as entry.
                if event.payload.get("parameters"):
                    entry["parameters"] = event.payload["parameters"]
                entries[event.symbol] = entry
            elif event.kind == "order_filled":
                entries.pop(event.symbol, None)
        return entries

    def _entry_coid(self, symbol: str, strategy: str, bar_ts) -> str:
        """Identity of the signal, not the clock, so a retry maps to the same id."""
        return f"{symbol.replace('/', '-')}-{bar_ts:%Y%m%d}-{strategy}"

    def _exit_coid(self, symbol: str, entry: dict, kind: str) -> str:
        base = entry.get("client_order_id") or symbol.replace("/", "-")
        return f"{base}-{kind}"

    def _available_cash(self, equity: float) -> float:
        getter = getattr(self.broker, "available_cash", None)
        if callable(getter):
            try:
                return float(getter())
            except Exception as exc:
                self._error("-", exc, "could not read available cash")
        return equity

    def _last_price(self, symbol: str) -> float | None:
        try:
            bars = self.market.bars(symbol, lookback_days=5)
        except Exception:
            return None
        if len(bars) == 0:
            return None
        return float(bars["close"].iloc[-1])

    def _closed_bars(self, symbol: str, now: datetime):
        """Bars up to the last *closed* period. An in-progress daily bar would
        let live trade on a number the backtest never saw."""
        bars = self.market.bars(symbol, lookback_days=LOOKBACK_BARS)
        if len(bars) and getattr(bars.index[-1], "date", lambda: None)() == now.date():
            return bars.iloc[:-1]
        return bars

    def _default_strategy(self, symbol: str) -> str:
        names = CRYPTO_STRATEGIES if "/" in symbol else STOCK_STRATEGIES
        for name in names:
            if self.settings.strategy_enabled(name):
                return name
        return ""

    def _headlines(self, symbol: str) -> list[str]:
        if not self.settings.advisor_enabled:
            return []
        try:
            from trades_ai.data.news import NewsFeed

            return NewsFeed(self.settings).headlines(symbol)
        except Exception as exc:
            self.journal.record(
                "error", symbol, {}, f"news feed unavailable: {type(exc).__name__}: {exc}"
            )
            return []

    def _strategy_kwargs(self, name: str, cls) -> dict:
        cfg = self.settings.strategy_config(name)
        allowed = set(getattr(cls.__init__, "__code__").co_varnames[1:])
        return {k: v for k, v in cfg.items() if k != "enabled" and k in allowed}

    def _error(self, symbol: str, exc: Exception, context: str) -> None:
        self.journal.record(
            "error",
            symbol,
            {"traceback": traceback.format_exc()},
            f"{context}: {type(exc).__name__}: {exc}",
        )

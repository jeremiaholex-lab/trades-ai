"""Command line entry point: backtest, run, report."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from trades_ai.backtest.engine import run_backtest
from trades_ai.backtest.metrics import is_enabled
from trades_ai.config import load_settings
from trades_ai.data.market import MarketData
from trades_ai.journal.trade_log import Journal
from trades_ai.strategies.breakout import BreakoutStrategy
from trades_ai.strategies.crypto_momentum import CryptoMomentumStrategy
from trades_ai.strategies.pullback import PullbackStrategy

# The journal holds the record of open stops, so it must not move when you
# happen to run the command from another directory.
PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_JOURNAL = PROJECT_ROOT / "journal.sqlite"


def journal_path() -> Path:
    """Where the journal lives.

    JOURNAL_PATH overrides the default so a container can point it at a mounted
    volume. Without this the journal sits in the image's writable layer, and a
    redeploy silently erases the stop book and the order-dedup history.
    """
    override = os.environ.get("JOURNAL_PATH", "").strip()
    if override:
        return Path(override)
    return DEFAULT_JOURNAL


STRATEGIES = {
    "breakout": BreakoutStrategy,
    "pullback": PullbackStrategy,
    "crypto_momentum": CryptoMomentumStrategy,
}


def build_strategy(name: str, settings):
    cls = STRATEGIES[name]
    cfg = settings.strategy_config(name)
    kwargs = {
        key: value
        for key, value in cfg.items()
        if key != "enabled" and key in _accepted_kwargs(cls)
    }
    return cls(**kwargs)


def _accepted_kwargs(cls) -> set[str]:
    return set(getattr(cls.__init__, "__code__").co_varnames[1:])  # type: ignore[union-attr]


def _cmd_backtest(args: argparse.Namespace, settings) -> int:
    if args.strategy not in STRATEGIES:
        raise SystemExit(f"unknown strategy: {args.strategy} (choose from {', '.join(STRATEGIES)})")

    strategy = build_strategy(args.strategy, settings)
    market = MarketData(settings)
    bars = market.bars(args.symbol, lookback_days=int(args.years * 365))

    result = run_backtest(bars, strategy, settings, args.symbol)
    m = result.metrics
    enabled = is_enabled(m)

    print("strategy   symbol  trades  win_rate  expectancy_R  profit_factor  max_dd%  return%  enabled")
    print(
        f"{strategy.name:<10} {args.symbol:<7} {m.trades:>6}  "
        f"{m.win_rate:>8.1%}  {m.expectancy_r:>12.3f}  {m.profit_factor:>13.2f}  "
        f"{m.max_drawdown_pct:>7.2f}  {m.total_return_pct:>7.2f}  "
        f"enabled={'yes' if enabled else 'no'}"
    )
    return 0


def _cmd_run(args: argparse.Namespace, settings) -> int:
    from trades_ai.advisor.llm import Advisor
    from trades_ai.broker.alpaca import Broker
    from trades_ai.journal.trade_log import Journal
    from trades_ai.notify.discord import DiscordNotifier
    from trades_ai.risk.manager import RiskManager
    from trades_ai.runner.scheduler import Runner

    journal = Journal(journal_path())
    try:
        broker = Broker(settings)
    except (RuntimeError, ValueError) as exc:
        print(f"cannot run: {exc}", file=sys.stderr)
        return 2

    notifier = DiscordNotifier(settings)
    if not notifier.enabled:
        print("alerts off: set DISCORD_WEBHOOK_URL to get cycle alerts")

    runner = Runner(
        settings=settings,
        market=MarketData(settings),
        broker=broker,
        risk=RiskManager(settings),
        advisor=Advisor(settings),
        journal=journal,
        notifier=notifier,
    )

    if args.once:
        actions = runner.cycle(dry_run=args.dry_run)
        for action in actions:
            print(action)
        return 0

    print("running: Ctrl+C to stop")
    runner.run_forever()
    return 0


def _cmd_report(args: argparse.Namespace, settings) -> int:
    from trades_ai.broker.alpaca import Broker
    from trades_ai.report.daily import build_daily_report, write_report

    day = args.date or __import__("datetime").date.today().isoformat()
    journal = Journal(journal_path())
    try:
        broker = Broker(settings)
        text = build_daily_report(journal, broker, day)
    except Exception as exc:
        # Never invent equity or a flat book: say the broker is unreachable.
        text = build_daily_report(journal, None, day, broker_error=f"{type(exc).__name__}: {exc}")

    path = write_report(text, date=day)
    print(f"report written: {path}")
    return 0


def _cmd_ai_eval(args: argparse.Namespace, settings) -> int:
    from trades_ai.ai.eval import build_eval_report, default_lookback_days, evaluate_decisions

    journal = Journal(journal_path())
    events = journal.events()
    market = MarketData(settings)
    lookback = default_lookback_days(events)

    def provider(symbol):
        return market.bars(symbol, lookback_days=lookback)

    from trades_ai.ai.shadow import BASELINE_PATH, PARAMETER_GRID_PATH
    from trades_ai.tools.parameter_grid import load_parameter_grid
    from trades_ai.tools.strategy_cards import load_baseline_cards

    try:
        baseline_cards = load_baseline_cards(BASELINE_PATH)
    except Exception:
        baseline_cards = None
    try:
        parameter_cards = load_parameter_grid(PARAMETER_GRID_PATH)
    except Exception:
        parameter_cards = None
    report = evaluate_decisions(
        events, settings, bars_provider=provider,
        baseline_cards=baseline_cards, parameter_cards=parameter_cards,
    )
    text = build_eval_report(report)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"ai-eval report written: {args.out}")
    else:
        print(text)
    return 0


def _cmd_ai_review(args: argparse.Namespace, settings) -> int:
    from datetime import datetime, timezone

    from trades_ai.ai.client import LLMClient
    from trades_ai.ai.eval import default_lookback_days, evaluate_decisions
    from trades_ai.ai.review import build_weekly_review
    from trades_ai.ai.shadow import BASELINE_PATH, PARAMETER_GRID_PATH
    from trades_ai.tools.journal_stats import stats_from_journal
    from trades_ai.tools.parameter_grid import load_parameter_grid
    from trades_ai.tools.strategy_cards import load_baseline_cards

    journal = Journal(journal_path())
    events = journal.events()
    market = MarketData(settings)
    lookback = default_lookback_days(events)

    def provider(symbol):
        return market.bars(symbol, lookback_days=lookback)

    try:
        baseline_cards = load_baseline_cards(BASELINE_PATH)
    except Exception:
        baseline_cards = None
    try:
        parameter_cards = load_parameter_grid(PARAMETER_GRID_PATH)
    except Exception:
        parameter_cards = None

    eval_report = evaluate_decisions(
        events, settings, bars_provider=provider,
        baseline_cards=baseline_cards, parameter_cards=parameter_cards,
    )
    review = build_weekly_review(
        events, eval_report,
        journal_stats=stats_from_journal(journal),
        client=None if args.no_ai else LLMClient(settings),
    )
    if args.out:
        out_path = Path(args.out)
    else:
        today = datetime.now(timezone.utc).date().isoformat()
        out_path = Path("reports") / f"ai-review-{today}.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(review.markdown, encoding="utf-8")
    print(
        f"weekly review written: {out_path} verdict={eval_report.verdict} "
        f"findings={len(review.findings)} proposals={len(review.proposals)} ai_draft={review.ai_draft_status}"
    )
    return 0


def _cmd_golive_check(args: argparse.Namespace, settings) -> int:
    from trades_ai.ai.eval import default_lookback_days, evaluate_decisions
    from trades_ai.ai.golive import build_golive_report, evaluate_go_live
    from trades_ai.ai.shadow import BASELINE_PATH, PARAMETER_GRID_PATH
    from trades_ai.tools.parameter_grid import load_parameter_grid
    from trades_ai.tools.strategy_cards import load_baseline_cards

    journal = Journal(journal_path())
    events = journal.events()
    market = MarketData(settings)
    lookback = default_lookback_days(events)

    def provider(symbol):
        return market.bars(symbol, lookback_days=lookback)

    try:
        baseline_cards = load_baseline_cards(BASELINE_PATH)
    except Exception:
        baseline_cards = None
    try:
        parameter_cards = load_parameter_grid(PARAMETER_GRID_PATH)
    except Exception:
        parameter_cards = None

    eval_report = evaluate_decisions(
        events, settings, bars_provider=provider,
        baseline_cards=baseline_cards, parameter_cards=parameter_cards,
    )
    report = evaluate_go_live(events, settings, eval_report)
    text = build_golive_report(report)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"go-live check written: {args.out} ready={report.ready}")
    else:
        print(text)
    return 0


def _cmd_dashboard(args: argparse.Namespace, settings) -> int:
    from trades_ai.dashboard.server import DashboardConfig, serve_dashboard

    config = DashboardConfig(
        title="trades-a1v2",
        journal_path=journal_path(),
        ai_enabled=getattr(settings, "ai_mode", "off") != "off",
    )
    return serve_dashboard(config, settings, host=args.host, port=args.port)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="trades-ai", description="Trading bot CLI")
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--config", default=None, help="path to settings.yaml")
    sub = parser.add_subparsers(dest="command", required=True)

    bt = sub.add_parser("backtest", help="Replay a strategy over history", parents=[shared])
    bt.add_argument("--strategy", required=True, choices=sorted(STRATEGIES))
    bt.add_argument("--symbol", required=True)
    bt.add_argument("--years", type=float, default=3.0)

    run = sub.add_parser("run", help="Run one cycle or loop", parents=[shared])
    run.add_argument("--once", action="store_true")
    run.add_argument("--dry-run", action="store_true")

    rep = sub.add_parser("report", help="Write the daily report", parents=[shared])
    rep.add_argument("--date", default=None)

    ev = sub.add_parser("ai-eval", help="Score shadow AI decisions hypothetically", parents=[shared])
    ev.add_argument("--out", default=None, help="write markdown report to this path instead of stdout")

    rev = sub.add_parser("ai-review", help="Weekly offline review (deterministic findings + optional AI draft)", parents=[shared])
    rev.add_argument("--out", default=None, help="report path (default: reports/ai-review-<date>.md)")
    rev.add_argument("--no-ai", action="store_true", help="skip the AI draft summary (deterministic only)")

    gl = sub.add_parser("go-live-check", help="Verify every Phase 8 go-live gate from journal data", parents=[shared])
    gl.add_argument("--out", default=None, help="write markdown report to this path instead of stdout")

    dash = sub.add_parser("dashboard", help="Serve the read-only live dashboard (localhost)", parents=[shared])
    dash.add_argument("--host", default="127.0.0.1")
    dash.add_argument("--port", type=int, default=8788)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = load_settings(getattr(args, "config", None))

    if args.command == "backtest":
        return _cmd_backtest(args, settings)

    if args.command == "run":
        return _cmd_run(args, settings)

    if args.command == "report":
        return _cmd_report(args, settings)

    if args.command == "ai-eval":
        return _cmd_ai_eval(args, settings)

    if args.command == "ai-review":
        return _cmd_ai_review(args, settings)

    if args.command == "go-live-check":
        return _cmd_golive_check(args, settings)

    if args.command == "dashboard":
        return _cmd_dashboard(args, settings)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

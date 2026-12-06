# trades-ai

A stock and crypto trading bot for Alpaca. It trades three simple, tested
strategies under hard risk limits, reads news as a veto filter, and writes you a
report each morning explaining every decision.

**Paper money first.** Live trading requires two deliberate switches.

## What it is not

It is not a profit machine and it does not predict prices. It is a disciplined
executor: small positions, a stop on every trade, a daily loss limit, and a
backtest that has to prove positive expectancy before a strategy is allowed to
run. Expect a slow grind, not a jackpot.

## Measured, on real data

3 years of Alpaca daily bars, 1% risk per trade, fees and slippage charged,
stops able to gap through:

| Strategy | Symbol | Trades | Win rate | Expectancy | Profit factor | Max drawdown | Return |
|---|---|---|---|---|---|---|---|
| breakout | SPY | 20 | 45.0% | +0.15R | 1.35 | 4.5% | +2.9% |
| breakout | QQQ | 17 | 41.2% | +0.18R | 1.31 | 3.6% | +2.8% |
| breakout | AAPL | 15 | 46.7% | +0.32R | 1.81 | 4.7% | +4.7% |
| pullback | SPY | 20 | 30.0% | -0.06R | 0.85 | 6.9% | -1.2% |
| crypto_momentum | BTC/USD | 22 | 36.4% | +0.37R | 1.65 | 5.2% | +7.8% |
| crypto_momentum | ETH/USD | 19 | 36.8% | +0.25R | 1.41 | 6.1% | +4.5% |

That is ~2-3% a year at 1% risk per trade. Small, real, and gated. `breakout`
passed on all three symbols and is enabled; `pullback` failed on SPY and stays
off, which is why the config ships it disabled.

## Setup

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
```

Create `.env` from `.env.example` and fill in your **paper** keys:

```
ALPACA_API_KEY=...
ALPACA_SECRET_KEY=...
```

Get them from the Alpaca dashboard under Paper Trading -> API Keys. Never commit
`.env`; it is gitignored. It is loaded automatically when the bot starts.

Optional, for the LLM news filter:

```
LLM_BASE_URL=https://api.openai.com/v1
LLM_API_KEY=...
LLM_MODEL=gpt-4o-mini
```

Without an LLM key the advisor falls back to keyword rules (halts, bankruptcy,
fraud, delisting) and still works.

## Commands

```powershell
# Prove a strategy over history before trusting it
trades-ai backtest --strategy breakout --symbol SPY --years 3
trades-ai backtest --strategy crypto_momentum --symbol BTC/USD --years 2

# See what the bot would do, without placing anything
trades-ai run --once --dry-run

# One real paper cycle
trades-ai run --once

# Run continuously (ctrl+C to stop)
trades-ai run

# Morning report
trades-ai report
```

`run --once --dry-run` journals every decision it would have taken and places
no orders. Use it first, every time.

## How a decision happens

1. **Signal.** A strategy sees a closed bar and fires. Stocks only during market
   hours; crypto around the clock.
2. **Advisor.** News headlines are checked. A clear hazard vetoes the trade. If
   the advisor is unreachable it says yes and lets risk decide (it fails open).
3. **Risk.** Position size must put no more than 1% of equity at risk, the stop
   must be below entry, the daily loss limit must not be hit, and there must be
   room for another position. Risk fails closed: any doubt means no.
4. **Order.** Stocks get an OTO order (buy, then a GTC stop-loss leg at the
   broker, so the stop survives the close and the runner being down). Crypto has no
   exchange stop on Alpaca, so the runner checks the stop every cycle and exits
   client-side.
5. **Journal.** Every signal, veto, rejection and order is written to
   `journal.sqlite` with a reason. The report is built from that.

## Risk defaults

| Setting | Default | Meaning |
|---|---|---|
| `risk.risk_per_trade_pct` | 1.0 | Max 1% of equity lost per trade |
| `risk.daily_loss_limit_pct` | 3.0 | Trading stops after a 3% daily loss |
| `risk.max_positions` | 5 | No more than 5 open positions |
| Margin | off | Cash account only |
| Shorting | off | Long only |

On a $100,000 paper account, 1% risk means a losing trade costs at most $1,000.

## Known limits (read these)

- **Crypto stops are checked every cycle, not held at the exchange.** Alpaca
  crypto orders cannot carry a stop leg. If the runner is not running, a crypto
  position has no stop. Close crypto manually before stopping the bot for long.
- **Stock stops are real broker orders** (OTO, GTC), so they survive the runner
  being down. Each cycle verifies a working protective order exists and journals
  `stop_unprotected` if not. Alpaca accepted this order shape on a paper account;
  the stop *child* leg appears only after the entry fills, so watch the first
  real fill for it.
- **The free Alpaca plan only serves the IEX feed.** `data.stock_feed: iex` is the
  default; set `sip` only with a paid subscription.
- **The backtest uses daily bars.** Intraday stop checks in live trading can fill
  slightly worse than the model.
- **Fills journaled by the runner are labelled `estimated`** when the exit price
  is taken from the last bar rather than a broker fill report.
- **The gate is manual.** `backtest` prints `enabled=yes/no`; it does not flip
  `config/settings.yaml` for you. That is deliberate: a human decides to fund a
  strategy.

## Layout

```
src/trades_ai/
  config.py          settings and env
  data/              Alpaca bars, news headlines
  strategies/        breakout, pullback, crypto_momentum
  backtest/          replay engine and the metrics that gate a strategy
  risk/              sizing and hard limits
  broker/            the only module that places orders
  advisor/           news veto, fails open
  journal/           SQLite record of every decision
  runner/            the loop and the CLI
  report/            daily markdown
```

## Before going live

Read `GO-LIVE.md`. It is a checklist, not a suggestion.

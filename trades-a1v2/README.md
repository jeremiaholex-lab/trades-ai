# trades-a1v2 — AI-augmented trading system

> **trades-a1v2 (experimental v2)** — same deterministic core as v1 (strategies, risk,
> broker, journal) plus an AI decision layer: Phase 1 tools supply facts (regime
> snapshot, scanner, news digest, journal stats, strategy cards, proven parameter
> grid, account state), an LLM returns a strict JSON decision, and validation +
> the unchanged risk manager dispose. Shipped config runs `ai.mode: shadow`
> (decisions journaled, nothing extra traded); `paper` execution and live capital
> stay gated by `ai-eval` / `go-live-check` — see [`PLAN.md`](PLAN.md).
> v1 at the repo root remains the untouched baseline/control. v2 has its own
> `.venv`, `.env` (fill in your **paper** keys via the installer below), and journal.
> Control metrics: [`BASELINE.md`](BASELINE.md) · parameter grid: [`PARAMETER_GRID.md`](PARAMETER_GRID.md).

## Install trades-a1v2 separately (one-liner, PowerShell)

```powershell
irm https://raw.githubusercontent.com/jeremiaholex-lab/trades-ai/master/trades-a1v2/install.ps1 | iex
```

Prefer git? The clone variant works too (public repo: no credentials needed):

```powershell
git clone https://github.com/jeremiaholex-lab/trades-ai.git $HOME\trades-ai-src; & $HOME\trades-ai-src\trades-a1v2\install.ps1
```

Either way it installs **only** `trades-a1v2` into `~\trades-a1v2` (v1's `~\trades-ai`
is untouched), then asks in-terminal for Alpaca paper keys (required), LLM key/base/model
(optional), and a Discord webhook (optional), writing them to `trades-a1v2\.env`.

![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue) ![Paper trading](https://img.shields.io/badge/trading-paper-green) ![166 tests passing](https://img.shields.io/badge/tests-166_passing-brightgreen) ![Runs on Fly.io](https://img.shields.io/badge/host-fly.io-purple)

A stock and crypto trading bot for Alpaca. It trades three simple, tested
strategies under hard risk limits, reads news as a veto filter, and writes you a
report each morning explaining every decision.

**Paper money first.** Live trading requires two deliberate switches.

## What it is not

It is not a profit machine and it does not predict prices. It is a disciplined
executor: small positions, a stop on every trade, a daily loss limit, and a
backtest that has to prove positive expectancy before a strategy is allowed to
run. Expect a slow grind, not a jackpot.

## System at a glance

```mermaid
flowchart LR
    Bars["Alpaca bars\n(IEX stocks · crypto)"] --> Strat["Strategies\nbreakout · pullback · crypto_momentum"]
    News["News headlines"] --> Adv["Advisor\nLLM veto · fails open"]
    Strat --> Adv
    Adv --> Risk["Risk\n1% sizing · 3% daily stop · max 5 · fails closed"]
    Risk -->|pass| Broker["Broker\nOTO+GTC stock stops\nclient-side crypto stops"]
    Risk -->|reject| Journal
    Broker --> Journal[("Journal\njournal.sqlite")]
    Journal --> Report["Morning report"]
    Journal --> Discord["Discord #trades-alerts"]
```

One 15-minute cycle, end to end:

```mermaid
sequenceDiagram
    participant S as Scheduler (15 min)
    participant A as Advisor
    participant R as Risk
    participant B as Alpaca
    participant J as Journal
    participant D as Discord
    S->>J: heartbeat
    S->>A: headlines for this signal?
    A-->>S: veto or pass (fails open)
    S->>R: size it, check limits
    R-->>S: pass or risk_reject (fails closed)
    S->>B: place OTO / market order
    S->>J: order_submitted / order_failed
    S->>D: alert on submitted, exited, errors…
```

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

```mermaid
xychart-beta
    title "3-year backtest: total return % at 1% risk per trade"
    x-axis ["breakout SPY", "breakout QQQ", "breakout AAPL", "pullback SPY", "momentum BTC", "momentum ETH"]
    y-axis "return %" -2 --> 8
    bar [2.9, 2.8, 4.7, -1.2, 7.8, 4.5]
```

That is ~2-3% a year at 1% risk per trade. Small, real, and gated. `breakout`
passed on all three symbols and is enabled; `pullback` failed on SPY and stays
off, which is why the config ships it disabled.

## Setup

### One-line install (Windows PowerShell)

Paste this into PowerShell:

```powershell
irm https://raw.githubusercontent.com/jeremiaholex-lab/trades-ai/master/install.ps1 | iex
```

It downloads this repo to `~\trades-ai`, checks for Python 3.12+ (offers a
`winget` install if missing), asks for your **Alpaca paper** keys in the
terminal, writes them to the local `.env` (gitignored — never commit it),
creates `.venv`, installs with `pip install -e .`, and offers one safe
dry-run cycle. Get paper keys at
[app.alpaca.markets/paper](https://app.alpaca.markets/paper) → API Keys.
Your keys are only written to `.env` on your machine; they are never sent
anywhere else, and `config/settings.yaml` ships with `mode: paper`.

### Manual setup (same steps by hand)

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

# Live dashboard (read-only; AI shadow panels included in v2):
trades-ai dashboard                      # http://127.0.0.1:8788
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

## The journal is the product

Every cycle leaves evidence in one SQLite table, and the morning report is
built from it — not from memory, not from logs:

```mermaid
erDiagram
    events {
        int id PK
        text ts
        text kind
        text symbol
        text payload
        text reason
        text coid UK
    }
```

`kind` is one of `signal`, `veto`, `risk_reject`, `order_submitted`,
`order_failed`, `order_filled`, `stop_exit`, `stop_unprotected`, `heartbeat`,
`error`, `report`. `coid` (client order id, unique) is what makes a resubmitted
order impossible: the journal is a constraint, not just a record. A healthy day
looks like a heartbeat every 15 minutes and zero `error` rows:

```sql
select kind, count(*) from events group by kind;
-- heartbeat | 96   (one per 15-minute cycle)
-- signal    | 3
-- veto      | 1
```

## Risk defaults

| Setting | Default | Meaning |
|---|---|---|
| `risk.risk_per_trade_pct` | 1.0 | Max 1% of equity lost per trade |
| `risk.daily_loss_limit_pct` | 3.0 | Trading stops after a 3% daily loss |
| `risk.max_positions` | 5 | No more than 5 open positions |
| Margin | off | Cash account only |
| Shorting | off | Long only |

On a $100,000 paper account, 1% risk means a losing trade costs at most $1,000.

## Alerts: your phone buzzes when it matters

A Discord channel webhook (`#trades-alerts`) is the whole alert config — one
URL in a Fly secret, no bot token, nothing in the repo. Only these prefixes
leave the journal for your phone; market-closed chatter and routine vetoes stay
quiet:

- `submitted`, `exited` — orders placed and closed
- `order failed`, `error`, `WARNING`, `halted`, `reconciled` — things that need you

Safety rails: messages are capped at 1900 characters, `allowed_mentions` is
forced off so a journal reason can never `@everyone`, and a failed send returns
`False` instead of raising — a dead webhook must never take the bot down.

## Running around the clock

```mermaid
flowchart TB
    subgraph Fly ["Fly.io · iad · about $4/mo"]
        Run["trades-ai run\nshared-cpu-1x / 512MB"]
        Vol[("trades_data · 1GB\n/data/journal.sqlite")]
        Run <--> Vol
    end
    Run --> Alpaca["Alpaca paper API"]
    Run --> LLM["LLM advisor API"]
    Run --> DiscordW["Discord webhook"]
```

No inbound traffic: the bot only calls out, so there is no public URL and no
`http_service` block — nothing to attack. The journal lives on a persistent
volume (survives restarts), and a weekly backup is just `sqlite3 .backup` →
`fly ssh sftp get` → delete the copy. Restart policy is `on-failure` with 10
retries: a crash-looping bot should be visible in `fly logs`, not silently
restarting forever.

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
  notify/            Discord webhook alerts
```

## Before going live

Read `GO-LIVE.md`. It is a checklist, not a suggestion.

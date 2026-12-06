# trades-ai Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a stock + crypto trading bot on Alpaca that trades three tested strategies under hard risk limits, with an AI news filter, a trade journal and a nightly report. Paper money first.

**Architecture:** Layered Python package: data → strategies → backtest → risk → broker. The AI advisor sits between strategy signals and order placement and can only veto or annotate, never invent a trade. Config in YAML, secrets in `.env`, every decision logged to SQLite.

**Tech Stack:** Python 3.12, `alpaca-py`, `pandas`, `pytest`, `PyYAML`, `httpx`, SQLite (stdlib).

**Spec:** design approved by the user in conversation on 2026-12-06. Summary: three simple strategies (breakout momentum, trend pullback, crypto momentum); 1% equity risked per trade; mandatory stops; 3% daily loss limit; max 5 positions; no margin, no shorting; AI advisor can veto only; paper trading first; live trading behind an explicit switch.

## Global Constraints

- Python 3.12 on Windows. Package name `trades_ai`, source under `src/`.
- All trading calls go through `broker/alpaca.py`. No other module imports the Alpaca trading client.
- Paper mode is the default and the only mode tests exercise. Live mode requires `mode: live` in config **and** `ALPACA_LIVE_CONFIRM=I_UNDERSTAND` in the environment, else `Broker` raises `RuntimeError`.
- Never log API keys, secrets or account numbers.
- Risk limits come from config, never hardcoded in strategies.
- No lookahead in the backtest: signals are computed on a closed bar, fills happen at the next bar's open.
- `equity` in config is the paper starting equity: 100000 USD. 1% risk = 1000 USD max loss per trade.

## Review Focus

Inputs and failure modes the spec implies but no single task fully owns. Each gets a test in the owning task.

1. **Crypto orders cannot carry stop-loss legs on Alpaca.** The runner must manage crypto stops client-side every cycle (tasks 8, 11).
2. **Market clock.** The stock loop must no-op when the US market is closed or the day is a holiday; crypto runs 24/7 (task 11).
3. **Fractional quantities.** Crypto sizes are fractional (6 decimals), stock sizes are whole shares; a size of 0 is a rejection, not an order (task 7).
4. **Advisor vs risk failure policy.** An LLM outage must not stop a trade from being risk-checked: the advisor fails open, the risk manager fails closed (task 10).
5. **Duplicate orders after a crash.** The journal records a client order id before submission so a retry never double-submits (task 9).

---

## File Structure

```
trades-ai/
  pyproject.toml
  README.md
  .env.example
  .gitignore
  config/settings.yaml
  src/trades_ai/
    __init__.py
    config.py
    data/__init__.py, market.py, news.py
    strategies/__init__.py, base.py, breakout.py, pullback.py, crypto_momentum.py
    backtest/__init__.py, engine.py, metrics.py
    risk/__init__.py, manager.py
    broker/__init__.py, alpaca.py
    advisor/__init__.py, llm.py
    journal/__init__.py, trade_log.py
    runner/__init__.py, scheduler.py, main.py
    report/__init__.py, daily.py
  tests/
    test_config.py, test_market.py, test_breakout.py, test_pullback.py,
    test_crypto_momentum.py, test_backtest.py, test_metrics.py, test_risk.py,
    test_broker.py, test_journal.py, test_advisor.py, test_scheduler.py,
    test_report.py
```

---

### Task 1: Project scaffold and config

**Files:**
- Create: `pyproject.toml`, `config/settings.yaml`, `.env.example`, `.gitignore`
- Create: `src/trades_ai/__init__.py`, `src/trades_ai/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces: `Settings` dataclass with fields `mode: str`, `equity: float`, `risk_per_trade_pct: float`, `daily_loss_limit_pct: float`, `max_positions: int`, `universe_stocks: list[str]`, `universe_crypto: list[str]`, `strategies: dict`, `advisor_enabled: bool`, `slippage_bps: float`, `crypto_fee_bps: float`, `api_key: str`, `secret_key: str`, `llm_base_url: str`, `llm_api_key: str`, `llm_model: str`.
- Produces: `load_settings(path: Path | None = None) -> Settings`. Reads `config/settings.yaml`, overrides secrets from environment (`ALPACA_API_KEY`, `ALPACA_SECRET_KEY`, `LLM_*`). `mode` must be `paper` or `live`, else `ConfigError`.

- [ ] **Step 1: Write the failing test** `tests/test_config.py`

```python
def test_load_settings_defaults(tmp_path):
    p = tmp_path / "settings.yaml"
    p.write_text("mode: paper\nequity: 100000\n")
    s = load_settings(p)
    assert s.mode == "paper"
    assert s.equity == 100000
    assert s.risk_per_trade_pct == 1.0
    assert s.daily_loss_limit_pct == 3.0
    assert s.max_positions == 5

def test_env_overrides_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "k")
    s = load_settings(tmp_path / "missing.yaml")  # falls back to defaults file
    assert s.api_key == "k"

def test_invalid_mode_raises(tmp_path):
    p = tmp_path / "settings.yaml"
    p.write_text("mode: yolo\n")
    with pytest.raises(ConfigError):
        load_settings(p)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_config.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'trades_ai.config'`

- [ ] **Step 3: Implement**

`config/settings.yaml`:

```yaml
mode: paper
equity: 100000
risk:
  risk_per_trade_pct: 1.0
  daily_loss_limit_pct: 3.0
  max_positions: 5
universe:
  stocks: [SPY, QQQ, AAPL, MSFT, NVDA, TSLA]
  crypto: ["BTC/USD", "ETH/USD"]
strategies:
  breakout: {enabled: true, lookback: 20, atr_stop_mult: 2.0}
  pullback: {enabled: true, sma_fast: 20, sma_slow: 50}
  crypto_momentum: {enabled: true, lookback: 20, atr_stop_mult: 2.0}
advisor:
  enabled: true
costs:
  slippage_bps: 5
  crypto_fee_bps: 10
schedule:
  crypto_interval_minutes: 15
  stock_interval_minutes: 15
```

`.env.example`:

```
ALPACA_API_KEY=
ALPACA_SECRET_KEY=
# Only needed for live trading, after paper results are reviewed:
# ALPACA_LIVE_CONFIRM=I_UNDERSTAND
LLM_BASE_URL=
LLM_API_KEY=
LLM_MODEL=
```

`.gitignore`: `.env`, `.cache/`, `journal.sqlite`, `reports/`, `__pycache__/`, `.pytest_cache/`, `*.egg-info/`.

`pyproject.toml`: src layout, dependencies `alpaca-py`, `pandas`, `PyYAML`, `httpx`, dev `pytest`.

`config.py`: `ConfigError(Exception)`; `load_settings` merges YAML with defaults, maps nested `risk:`/`universe:`/`costs:` keys onto flat fields, applies env overrides.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_config.py -v`
Expected: PASS (3 tests)

- [ ] **Step 5: Commit**

```bash
git init && git add -A && git commit -m "feat: project scaffold and config loader"
```

---

### Task 2: Market data

**Files:**
- Create: `src/trades_ai/data/market.py`
- Test: `tests/test_market.py`

**Interfaces:**
- Produces: `MarketData(settings, cache_dir=None)` with:
  - `bars(symbol: str, timeframe: str = "1Day", lookback_days: int = 365) -> pd.DataFrame` with DatetimeIndex `ts` (UTC) and columns `open, high, low, close, volume`, sorted ascending, no NaNs.
  - `is_crypto(symbol: str) -> bool` (static): `True` when `"/"` is in the symbol.
- Uses Alpaca data clients behind a thin `_fetch(symbol, start, end) -> pd.DataFrame` seam that tests monkeypatch. Disk cache at `.cache/bars/{safe_symbol}_{timeframe}.csv`, refreshed when the cached last bar is older than the requested end.

- [ ] **Step 1: Write the failing test**

```python
def test_is_crypto():
    assert MarketData.is_crypto("BTC/USD") is True
    assert MarketData.is_crypto("AAPL") is False

def test_bars_shape_and_cache(tmp_path, monkeypatch, settings):
    calls = []
    def fake_fetch(self, symbol, start, end):
        calls.append(symbol)
        return pd.DataFrame({"open": [1.0], "high": [2.0], "low": [0.5],
                             "close": [1.5], "volume": [10]},
                            index=pd.DatetimeIndex([pd.Timestamp("2026-01-02", tz="UTC")]))
    monkeypatch.setattr(MarketData, "_fetch", fake_fetch)
    md = MarketData(settings, cache_dir=tmp_path)
    df = md.bars("AAPL")
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert df.index.is_monotonic_increasing
    md.bars("AAPL")  # second call served from cache
    assert calls == ["AAPL"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_market.py -v`
Expected: FAIL, `MarketData` not defined.

- [ ] **Step 3: Implement `MarketData`**

`_fetch` picks the crypto client when `is_crypto(symbol)`, else the stock client, from `alpaca.data.historical`. `bars()` clamps to `lookback_days`, normalizes column names to lowercase, drops rows with missing OHLC, sorts by index, and writes/reads the CSV cache.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_market.py -v` → PASS

- [ ] **Step 5: Commit** `git add -A && git commit -m "feat: market data layer with cache"`

---

### Task 3: Strategy interface and breakout strategy

**Files:**
- Create: `src/trades_ai/strategies/base.py`, `src/trades_ai/strategies/breakout.py`
- Test: `tests/test_breakout.py`

**Interfaces:**
- Produces in `base.py`:

```python
class Strategy(Protocol):
    name: str
    def entries(self, bars: pd.DataFrame) -> pd.Series: ...        # bool, index-aligned
    def stop_price(self, bars: pd.DataFrame, i: int) -> float: ... # long stop for entry at bar i
```

- Produces: `BreakoutStrategy(lookback: int = 20, atr_stop_mult: float = 2.0)` with `name = "breakout"`.
  - `entries`: `True` at bar `i` when `close[i] > high[i-lookback:i].max()` (prior bars only).
  - `stop_price`: `close[i] - atr_stop_mult * ATR(14)[i]`, floored at a positive value.

- [ ] **Step 1: Write the failing test** with synthetic bars: a flat range of 30 bars then a bar closing above the range high must fire on the breakout bar only; a choppy series with no new high must produce no entries; `stop_price` must be below `close`.

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_breakout.py -v`
Expected: FAIL, `BreakoutStrategy` not defined.

- [ ] **Step 3: Implement** `base.py` (`Strategy` protocol) and `breakout.py` (rolling prior-window max via `bars["high"].shift(1).rolling(lookback).max()`, ATR via true-range rolling mean).

- [ ] **Step 4: Run test to verify it passes** → PASS

- [ ] **Step 5: Commit** `git commit -am "feat: strategy interface and breakout strategy"`

---

### Task 4: Pullback and crypto momentum strategies

**Files:**
- Create: `src/trades_ai/strategies/pullback.py`, `src/trades_ai/strategies/crypto_momentum.py`
- Test: `tests/test_pullback.py`, `tests/test_crypto_momentum.py`

**Interfaces:**
- `PullbackStrategy(sma_fast: int = 20, sma_slow: int = 50)`, `name = "pullback"`: entry when `close > SMA50` (uptrend), `low <= SMA20`, and `close > SMA20` (reclaimed). Stop at the lowest low of the last 5 bars minus 0.5%.
- `CryptoMomentumStrategy(lookback: int = 20, atr_stop_mult: float = 2.0)`, `name = "crypto_momentum"`: same entry rule as breakout, stop `close - atr_stop_mult * ATR(14)`.

- [ ] **Step 1: Write failing tests** (each strategy: fires in the intended pattern, silent outside it, stop below entry).
- [ ] **Step 2: Run tests to verify they fail** → FAIL, classes not defined.
- [ ] **Step 3: Implement both strategies** against the `Strategy` protocol.
- [ ] **Step 4: Run tests to verify they pass** → PASS
- [ ] **Step 5: Commit** `git commit -am "feat: pullback and crypto momentum strategies"`

---

### Task 5: Backtest engine and metrics

**Files:**
- Create: `src/trades_ai/backtest/engine.py`, `src/trades_ai/backtest/metrics.py`
- Test: `tests/test_backtest.py`, `tests/test_metrics.py`

**Interfaces:**
- Produces in `engine.py`:

```python
@dataclass
class Trade:
    symbol: str; entry_ts: pd.Timestamp; entry_price: float
    exit_ts: pd.Timestamp; exit_price: float; qty: float
    pnl: float; r_multiple: float; exit_reason: str  # "stop" | "signal"

@dataclass
class BacktestResult:
    trades: list[Trade]; equity_curve: pd.Series; metrics: Metrics

def run_backtest(bars: pd.DataFrame, strategy: Strategy, settings: Settings,
                 symbol: str, starting_equity: float | None = None) -> BacktestResult
```

- Produces in `metrics.py`:

```python
@dataclass
class Metrics:
    trades: int; win_rate: float; avg_win: float; avg_loss: float
    expectancy_usd: float; expectancy_r: float; profit_factor: float
    max_drawdown_pct: float; total_return_pct: float

def compute_metrics(trades: list[Trade], equity_curve: pd.Series,
                    starting_equity: float) -> Metrics
def is_enabled(metrics: Metrics) -> bool  # expectancy_r > 0 and max_drawdown_pct < 25
```

- Rules: entry at next bar open after a signal close; exit at stop when `low[i] <= stop` (fill at stop), else at next open after an exit signal; costs: `slippage_bps` each side, plus `crypto_fee_bps` each side for crypto; one position at a time; size = full equity per position for the backtest (risk sizing is exercised live, not in the backtest).

- [ ] **Step 1: Write failing tests**

```python
def test_no_lookahead():
    # entry signal on bar i must fill at bars["open"].iloc[i+1]
def test_stop_exit_at_stop_price():
    # a bar whose low pierces the stop exits exactly at the stop price
def test_metrics_known_series():
    # wins [2, 2], losses [-1, -1] -> win_rate 0.5, expectancy_r math checks out
def test_is_enabled_rejects_negative_expectancy():
```

- [ ] **Step 2: Run tests to verify they fail** → FAIL
- [ ] **Step 3: Implement engine and metrics** (single loop over bars, apply costs on both legs, track equity mark-to-market).
- [ ] **Step 4: Run tests to verify they pass** → PASS
- [ ] **Step 5: Commit** `git commit -am "feat: backtest engine and metrics"`

---

### Task 6: Backtest CLI

**Files:**
- Create: `src/trades_ai/runner/main.py`
- Modify: `pyproject.toml` (script entry `trades-ai = trades_ai.runner.main:main`)
- Test: `tests/test_backtest_cli.py`

**Interfaces:**
- Produces: `main(argv: list[str] | None = None) -> int` with argparse subcommands `backtest`, `run`, `report` (only `backtest` implemented in this task; the others are wired in later tasks).
- `trades-ai backtest --strategy breakout --asset stocks --symbol SPY --years 3` prints a table: strategy, symbol, trades, win rate, expectancy (R), profit factor, max drawdown, total return, enabled yes/no.
- Uses `MarketData`, the strategy registry (`{"breakout": BreakoutStrategy, "pullback": PullbackStrategy, "crypto_momentum": CryptoMomentumStrategy}` built from settings), `run_backtest`, `is_enabled`.

- [ ] **Step 1: Write the failing test** invoking `main(["backtest", "--strategy", "breakout", "--symbol", "SPY", "--years", "1"])` with a fake `MarketData` monkeypatched and asserting the printed line contains `breakout` and `enabled=`.
- [ ] **Step 2: Run test to verify it fails** → FAIL
- [ ] **Step 3: Implement `main.py`** with argparse.
- [ ] **Step 4: Run test to verify it passes** → PASS
- [ ] **Step 5: Commit** `git commit -am "feat: backtest CLI"`

---

### Task 7: Risk manager

**Files:**
- Create: `src/trades_ai/risk/manager.py`
- Test: `tests/test_risk.py`

**Interfaces:**
- Produces:

```python
@dataclass
class RiskDecision:
    allowed: bool; qty: float | None; stop_price: float; reason: str

class RiskManager:
    def __init__(self, settings: Settings)
    def size(self, symbol: str, price: float, stop_price: float, equity: float,
             open_positions: int, day_pnl: float, held_symbols: set[str]) -> RiskDecision
    def daily_halt(self, day_pnl: float, equity: float) -> bool
```

- Rules (each its own test):
  - `qty = equity * risk_per_trade_pct/100 / (price - stop_price)`; stocks floored to int shares; crypto rounded to 6 dp.
  - Reject when `stop_price >= price` or `stop_price <= 0`.
  - Reject when `qty` rounds to 0.
  - Reject when `open_positions >= max_positions`.
  - Reject when `symbol` already held.
  - Reject all entries when `daily_halt(day_pnl, equity)` (day_pnl <= -daily_loss_limit_pct% of equity).

- [ ] **Step 1: Write failing tests** for every rule above with exact numbers: equity 100000, 1% = 1000 risk, price 100, stop 90 → 100 shares.

```python
def test_size_stock_whole_shares(settings):
    d = RiskManager(settings).size("AAPL", 100.0, 90.0, 100000, 0, 0.0, set())
    assert d.allowed and d.qty == 100
def test_size_crypto_fractional(settings):
    d = RiskManager(settings).size("BTC/USD", 50000.0, 49000.0, 100000, 0, 0.0, set())
    assert d.allowed and d.qty == 1.0
def test_rejects_daily_loss_limit(settings):
    d = RiskManager(settings).size("AAPL", 100.0, 90.0, 100000, 0, -3000.0, set())
    assert not d.allowed and "daily" in d.reason
```

- [ ] **Step 2: Run tests to verify they fail** → FAIL
- [ ] **Step 3: Implement `RiskManager`**
- [ ] **Step 4: Run tests to verify they pass** → PASS
- [ ] **Step 5: Commit** `git commit -am "feat: risk manager"`

---

### Task 8: Alpaca broker wrapper

**Files:**
- Create: `src/trades_ai/broker/alpaca.py`
- Test: `tests/test_broker.py`

**Interfaces:**
- Produces:

```python
@dataclass
class Position: symbol: str; qty: float; avg_entry_price: float; market_value: float

class Broker:
    def __init__(self, settings: Settings, client=None)
    def account_equity(self) -> float
    def positions(self) -> list[Position]
    def is_market_open(self) -> bool
    def submit_entry(self, symbol: str, qty: float, stop_price: float,
                     client_order_id: str) -> str
    def submit_exit(self, symbol: str, qty: float, client_order_id: str) -> str
```

- Behavior:
  - Constructs `TradingClient(api_key, secret, paper=(mode == "paper"))` when `client` is None.
  - Live guard: `mode == "live"` and `os.environ.get("ALPACA_LIVE_CONFIRM") != "I_UNDERSTAND"` → `RuntimeError`.
  - Stocks: bracket market order with a stop-loss leg at `stop_price` (GTC).
  - Crypto: plain market order, no stop leg (Alpaca crypto has no bracket/stop legs); the runner manages the stop client-side (Review Focus 1).
  - Every order uses the given `client_order_id`.

- [ ] **Step 1: Write failing tests** against a fake client:

```python
def test_live_requires_confirmation(settings_live, monkeypatch):
    monkeypatch.delenv("ALPACA_LIVE_CONFIRM", raising=False)
    with pytest.raises(RuntimeError, match="ALPACA_LIVE_CONFIRM"):
        Broker(settings_live)
def test_stock_entry_has_stop_leg(settings, fake_client):
    b = Broker(settings, client=fake_client)
    b.submit_entry("AAPL", 10, 95.0, "coid-1")
    order = fake_client.submitted[0]
    assert order.order_class == "bracket"
    assert order.stop_loss.stop_price == 95.0
def test_crypto_entry_has_no_stop_leg(settings, fake_client):
    b = Broker(settings, client=fake_client)
    b.submit_entry("BTC/USD", 0.01, 49000.0, "coid-2")
    assert fake_client.submitted[0].order_class == "simple"
```

- [ ] **Step 2: Run tests to verify they fail** → FAIL
- [ ] **Step 3: Implement `Broker`** using `alpaca.trading.client.TradingClient`, `MarketOrderRequest`, `StopLossRequest`, `OrderSide`, `TimeInForce`.
- [ ] **Step 4: Run tests to verify they pass** → PASS
- [ ] **Step 5: Commit** `git commit -am "feat: Alpaca broker wrapper with paper/live gate"`

---

### Task 9: Trade journal

**Files:**
- Create: `src/trades_ai/journal/trade_log.py`
- Test: `tests/test_journal.py`

**Interfaces:**
- Produces:

```python
@dataclass
class Event: id: int; ts: str; kind: str; symbol: str; payload: dict; reason: str

class Journal:
    def __init__(self, path: str | Path = "journal.sqlite")
    def record(self, kind: str, symbol: str, payload: dict, reason: str = "") -> int
    def events(self, since: str | None = None, kind: str | None = None) -> list[Event]
    def has_client_order_id(self, coid: str) -> bool
```

- `kind` values: `signal`, `veto`, `risk_reject`, `order_submitted`, `order_filled`, `stop_exit`, `error`, `report`.
- Dedup (Review Focus 5): `record("order_submitted", ..., {"client_order_id": coid})` raises `DuplicateOrderError` if the coid is already logged; the runner records before submitting.

- [ ] **Step 1: Write failing tests**: roundtrip record/events; filter by kind; duplicate coid raises.
- [ ] **Step 2: Run tests to verify they fail** → FAIL
- [ ] **Step 3: Implement `Journal`** with `sqlite3`, table `events(id INTEGER PRIMARY KEY, ts TEXT, kind TEXT, symbol TEXT, payload TEXT, reason TEXT, coid TEXT UNIQUE)`.
- [ ] **Step 4: Run tests to verify they pass** → PASS
- [ ] **Step 5: Commit** `git commit -am "feat: SQLite trade journal with order dedup"`

---

### Task 10: AI advisor

**Files:**
- Create: `src/trades_ai/data/news.py`, `src/trades_ai/advisor/llm.py`
- Test: `tests/test_advisor.py`

**Interfaces:**
- Produces `NewsFeed(settings).headlines(symbol: str, limit: int = 10) -> list[str]` (Yahoo Finance RSS, no key; failures return `[]`).
- Produces:

```python
@dataclass
class Advice:
    allow: bool; reason: str; tags: list[str]

class Advisor:
    def __init__(self, settings: Settings)
    def review(self, symbol: str, headlines: list[str], signal_reason: str) -> Advice
    def summarize(self, events: list[Event]) -> str
```

- Behavior:
  - No `llm_api_key` → deterministic keyword rules: veto when a headline contains any of `halt, bankruptcy, fraud, delisting, going concern, investigation`; else allow with reason `"rule-based: no hazards"`.
  - LLM configured: `httpx.post(f"{llm_base_url}/chat/completions", ...)` with a strict system prompt asking for JSON `{"allow": bool, "reason": str, "tags": [str]}`.
  - **Fail open** (Review Focus 4): any timeout, HTTP error or unparseable reply → `Advice(allow=True, reason="advisor unavailable: <err>", tags=["advisor_error"])`.

- [ ] **Step 1: Write failing tests** with a fake httpx transport:

```python
def test_keyword_veto_without_llm(settings):
    a = Advisor(settings).review("AAPL", ["Trading halted pending news"], "breakout")
    assert a.allow is False and "halt" in a.reason
def test_llm_error_fails_open(settings_with_llm, monkeypatch):
    # httpx raises TimeoutException -> allow True, tags contain advisor_error
def test_llm_veto_parsed(settings_with_llm, monkeypatch):
    # response {"allow": false, "reason": "lawsuit", "tags": ["legal"]} -> allow False
```

- [ ] **Step 2: Run tests to verify they fail** → FAIL
- [ ] **Step 3: Implement `NewsFeed` and `Advisor`**
- [ ] **Step 4: Run tests to verify they pass** → PASS
- [ ] **Step 5: Commit** `git commit -am "feat: AI advisor with fail-open policy"`

---

### Task 11: Runner and scheduler

**Files:**
- Create: `src/trades_ai/runner/scheduler.py`
- Modify: `src/trades_ai/runner/main.py` (wire the `run` subcommand)
- Test: `tests/test_scheduler.py`

**Interfaces:**
- Produces:

```python
class Runner:
    def __init__(self, settings, market, broker, risk, advisor, journal)
    def cycle(self, now: datetime, dry_run: bool = False) -> list[str]  # human-readable actions
    def run_forever(self) -> None
```

- `cycle` logic:
  1. `day_pnl` from broker account history; if `risk.daily_halt(...)` → journal `risk_reject`, no entries this cycle.
  2. Manage open positions: for crypto positions, if price <= stored stop → `submit_exit` (Review Focus 1). Stocks exit via their bracket stop leg.
  3. Stocks only when `broker.is_market_open()` (Review Focus 2); crypto always.
  4. For each symbol in universe, compute the latest signal from the last N bars. On entry: `advisor.review` → journal `signal`/`veto` → `risk.size` → journal `risk_reject` or `order_submitted` (record coid first) → `broker.submit_entry`.
  5. `dry_run` → journal and return action strings, never call the broker.
- `run_forever`: sleep per asset class interval, catch exceptions per cycle into journal `error`, graceful `KeyboardInterrupt` shutdown.
- `trades-ai run --once [--dry-run]` executes a single cycle; `trades-ai run` loops.

- [ ] **Step 1: Write failing tests** with fakes:

```python
def test_market_closed_skips_stocks(runner_factory):
    r = runner_factory(market_open=False)
    actions = r.cycle(now)
    assert not any("AAPL" in a and "submitted" in a for a in actions)
def test_daily_halt_blocks_entries(runner_factory):
    # day_pnl = -3500 -> no order_submitted journal events
def test_dry_run_never_calls_broker(runner_factory):
    # broker.submit_entry raises AssertionError if called
def test_crypto_stop_exits_position(runner_factory):
    # held BTC/USD at stop -> submit_exit called
```

- [ ] **Step 2: Run tests to verify they fail** → FAIL
- [ ] **Step 3: Implement `Runner`** and wire `run` in `main.py`.
- [ ] **Step 4: Run tests to verify they pass** → PASS
- [ ] **Step 5: Commit** `git commit -am "feat: runner and scheduler"`

---

### Task 12: Daily report

**Files:**
- Create: `src/trades_ai/report/daily.py`
- Modify: `src/trades_ai/runner/main.py` (wire `report`)
- Test: `tests/test_report.py`

**Interfaces:**
- Produces `build_daily_report(journal: Journal, broker: Broker, date: str) -> str` (markdown) and `write_report(text: str, out_dir: Path = Path("reports")) -> Path` (`reports/YYYY-MM-DD.md`).
- Sections: Summary (equity, day P&L, trades closed), Trades table (symbol, side, qty, entry, exit, P&L, reason), Open positions, Vetoes (advisor + risk with reasons), Errors, Advisor summary paragraph (via `Advisor.summarize`, optional).

- [ ] **Step 1: Write the failing test** with a fixture journal containing one trade, one veto and one error; assert the markdown contains all three sections and the veto reason.
- [ ] **Step 2: Run test to verify it fails** → FAIL
- [ ] **Step 3: Implement `daily.py`** and the `report` subcommand (`trades-ai report --date 2026-12-06`).
- [ ] **Step 4: Run test to verify it passes** → PASS
- [ ] **Step 5: Commit** `git commit -am "feat: daily markdown report"`

---

### Task 13: End-to-end paper run (manual)

**Files:**
- Create: `.env` (untracked, from `.env.example`)
- Modify: none

- [ ] **Step 1:** User fills `.env` with Alpaca paper keys. Keys never go in chat.
- [ ] **Step 2:** Run `pytest -q`; all green.
- [ ] **Step 3:** Run `trades-ai run --once --dry-run` and read the journal: signals, vetoes and rejections must make sense.
- [ ] **Step 4:** Run `trades-ai run --once` once during market hours and once outside; confirm stock orders only in the first.
- [ ] **Step 5:** Schedule `trades-ai run` (Windows Task Scheduler, every 15 minutes) and let it run one full week.
- [ ] **Step 6:** Run `trades-ai report` each morning; review together. Success = no risk-limit violations in the journal and the report explains every trade.

---

### Task 14: Docs and go-live checklist

**Files:**
- Create: `README.md`, `GO-LIVE.md`

- [ ] **Step 1:** `README.md`: what it is, setup (Python 3.12, `pip install -e .[dev]`), keys in `.env`, commands (`backtest`, `run --once --dry-run`, `run`, `report`), how the advisor and risk limits work.
- [ ] **Step 2:** `GO-LIVE.md` checklist, all required before `mode: live`:
  - 3+ months of paper trading, 60+ closed trades.
  - Backtest expectancy_r > 0 for every enabled strategy, max drawdown < 25%.
  - Paper expectancy_r > 0, max drawdown < 10%.
  - Zero risk-limit violations in the journal.
  - Start live with 10% of capital; scale only after 3 more profitable months.
  - `ALPACA_LIVE_CONFIRM=I_UNDERSTAND` is set by the user, never by the bot.
- [ ] **Step 3:** Commit.

---

## Self-Review Notes

- Spec coverage: data (T2), strategies (T3-4), backtest (T5-6), risk (T7), broker (T8), journal (T9), advisor (T10), scheduler (T11), report (T12), paper validation (T13), docs (T14).
- Type consistency: `RiskDecision.qty` is `float` everywhere (int shares are floored floats); `Journal.record` returns the row id; `Broker.submit_*` returns the Alpaca order id.
- Deliberately deferred to v2: dashboard, shorting, options, earnings-based filters, per-strategy capital allocation, trailing stops in the backtest.

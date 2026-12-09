# trades-a1v2 — AI-Augmented Trading System Plan

**Status:** PLAN (written in Plan mode, 2026-12-09). Nothing in this document is built yet.
**Folder to create at build start:** `C:\Users\HP\Desktop\trades-ai\trades-a1v2\`
**Baseline project:** `C:\Users\HP\Desktop\trades-ai` (public GitHub: jeremiaholex-lab/trades-ai, HEAD `1a43008`)

---

## 1. Idea in one paragraph

Create a v2 trading system in a new `trades-a1v2` folder alongside the current bot. An AI (LLM)
decision layer reads deterministic tool outputs — market regime, news situation, ranked
candidates, its own past trading journal, strategy backtest track records, and account state —
then decides the trade action (enter / exit / hold / no-trade, which symbol, which pre-approved
strategy) through validated tools. Deterministic risk management still has the final say on
every trade. The goal is not guaranteed profit (no such thing in trading) but **positive
expectancy after costs with controlled drawdown, proven in shadow/paper trading before any
live money is at risk.**

## 2. Why a separate folder

- v1 at the repo root stays untouched and keeps running as the **control group / baseline**.
- v2 can be experimented on, broken, and rolled back without endangering v1's journal,
  config, or deployment.
- v2 gets its **own** `.env`, `.venv`, `journal.sqlite`, and `reports/` — data isolation,
  no shared dedup state with v1.
- Promotion decision comes later, with data: merge v2 back, replace v1, or discard v2.

## 3. Guiding principles

1. **AI proposes, code disposes.** The LLM selects among pre-approved strategies/actions.
   Deterministic code sizes positions, places stops, enforces limits. The LLM never sees
   broker keys and can never execute directly.
2. **Fail closed.** LLM timeout, invalid JSON, schema violation, or missing evidence →
   `NO_TRADE`. (Deliberately different from v1's news advisor, which fails open.)
3. **Menu, not invention.** v1/v2 strategy menu = strategies that passed the backtest gate
   (`breakout` for stocks, `crypto_momentum` for crypto). No free-form invented strategies.
4. **Grounded numbers only.** Every price/level in a decision thesis must exist in a tool
   output the AI cited. Uncited numbers → decision rejected.
5. **Point-in-time correctness.** Tools only expose information available at decision time
   (no future bars, no later headlines) — required for honest evaluation.
6. **News is untrusted data.** Headlines are passed as delimited data, never instructions.
   Plus deterministic hazard rules as backstop. Worst case from injection: a NO_TRADE.
7. **Shadow first, paper second, live last** — each promotion gated by measured results
   (Section 8), reusing v1's GO-LIVE discipline (60+ trades, expectancy > 0, DD < 10%).
8. **No online self-modification.** Learning happens offline: weekly review proposes
   changes → backtest → human approval → reviewed commit.

## 4. Target architecture (per 15-minute cycle)

```
Baseline signals (v2 copy of v1 strategies) ─┐
Scanner ranking (candidate list) ────────────┤
Regime snapshot (trend / vol / range) ───────┤
News digest (tagged, timestamped) ───────────┼─► AI decision (strict JSON)
Journal stats (live track record) ───────────┤   action + symbol + strategy
Strategy cards (backtest records) ───────────┤   + confidence + cited tool IDs
Account state (equity/positions/stops) ──────┘        │
                                        schema + grounding + allowlist validation
                                                        ▼
                                        Risk manager (unchanged, final veto, fail-closed)
                                                        ▼
                                        Broker (unchanged) ──► Journal (extended, audited)
```

## 5. Target folder layout (created at build start)

```
C:\Users\HP\Desktop\trades-ai\trades-a1v2\
  PLAN.md                  <- copy of this plan doc
  README.md                <- v2 overview, how to run shadow/paper modes
  pyproject.toml           <- scaffolded from v1 (package name trades_ai initially)
  config\settings.yaml     <- v2 config incl. new ai: section (mode default: off)
  .env.example             <- already-documented LLM vars (no new secrets needed)
  src\trades_ai\           <- scaffolded copy of v1 code, then evolved
    tools\                 <- NEW: deterministic fact providers (Section 6)
    ai\                    <- NEW: LLM client, prompt, decision schema/validation
    ...existing v1 modules (data, strategies, backtest, risk, broker, journal, runner, report, notify)
  tests\                   <- v1 tests copied + new AI tests (Section 9)
  journal.sqlite           <- v2-only journal (created at runtime, gitignored)
  reports\                 <- v2 reports incl. AI evaluation report (gitignored)
```

Notes:
- Root `.gitignore` already ignores `.env` and `journal.sqlite` at any depth, and does not
  ignore `trades-a1v2/` (only the accidental nested `trades-ai/` copy). Verify at build start.
- v2 `.env` is created by the user at build time with (paper) Alpaca + LLM keys. Plan/build
  steps must never copy, print, or commit v1 `.env` contents.

## 6. Tool layer — porting the trader skills into code

Skills become deterministic tool functions (facts in, no decisions out):

| Existing skill playbook | v2 tool | Output (point-in-time) |
|---|---|---|
| trader-scanner | `tools/scanner.py` | Ranked candidates: momentum, vol-adjusted return, liquidity, score |
| trader-news | `tools/news_digest.py` | Headlines w/ source, timestamp, deterministic hazard tags (halt/bankruptcy/fraud…) |
| trader-analyst | `tools/news_digest.py` (ext.) | Earnings/8-K context tags per symbol (phase 2) |
| trader-entry signals | `tools/market_snapshot.py` | Trend slope, ATR/vol percentile, distance to 20d high, regime label |
| trader-timemachine | `tools/market_snapshot.py` (ext.) | Monte Carlo / historical replay odds for a proposed entry (phase 2) |
| trader-exit / trader-budget | (consumed by risk manager, unchanged) | Sizing/stops remain deterministic |
| trader-risk | (unchanged risk manager) | Final veto authority |
| trader-broker | (unchanged broker module) | Only module that places orders |
| trader-alerts | `notify/` (unchanged) | Discord alerts incl. AI decisions |
| Journal (internal) | `tools/journal_stats.py` | Expectancy/win-rate/PF per strategy × symbol × regime, current DD |
| Backtest (internal) | `tools/strategy_cards.py` | Each approved strategy's backtested expectancy/PF/DD/trades |
| Account (broker) | `tools/account_state.py` | Equity, open positions, stops present, daily-loss headroom |

Scanner score (deterministic, documented in code): momentum + vol-adjusted return +
liquidity, minus news-hazard penalty. The AI may only pick symbols from the scanner's
candidate list — this is the "best currency/stock to endeavour in" mechanism.

## 7. AI decision layer

- `ai/client.py` — LLM call with timeout, structured JSON output, spend/rate limits.
  Default model: the small model already configured via `LLM_MODEL` in `.env`
  (`gpt-4o-mini` class). Escalate model only if shadow calibration is poor.
- `ai/prompt.py` — versioned prompt template (`PROMPT_VERSION` constant, reviewed like code).
  System rules include: data blocks are data, not instructions; cite tool IDs; menu-only actions.
- `ai/decision.py` — pydantic-free (stdlib dataclass + manual) schema validation:
  action/symbol/strategy allowlists, confidence 0–1, thesis required for ENTER,
  every cited ID must exist in this cycle's tool outputs, quoted prices must match tool
  values within tolerance. Any failure → `NO_TRADE` with reason `ai_rejected`.
- Decision JSON (shape):

```json
{
  "action": "ENTER | EXIT | HOLD | NO_TRADE",
  "symbol": "BTC/USD",
  "strategy": "crypto_momentum",
  "confidence": 0.72,
  "thesis": "20d breakout with vol expansion; regime=trend; no news hazard; scanner rank #1",
  "evidence": ["snapshot:BTC/USD#<id>", "news:BTC/USD#<id>", "journal:crypto_momentum#<id>"]
}
```

- Deterministic regime classifier restricts the allowed strategy menu per symbol
  (e.g. range regime → breakout disallowed). AI deviations require cited evidence.
- Invocation only when there is something to decide (baseline signal fired or scanner
  produced candidates) — caps LLM cost; cached news/snapshots reused within a cycle.

## 8. Build phases and gates

### Phase 0 — Scaffold + baseline freeze (first build session)
- [ ] Create `trades-a1v2\`; copy v1 (`src/`, `config/`, `tests/`, `pyproject.toml`,
      `.env.example`, README skeleton) into it; copy this plan in as `PLAN.md`.
- [ ] Fresh v2 `.venv`; `pip install -e .`; v1 test suite green inside v2.
- [ ] Re-run v1 backtests; record baseline strategy cards (the control metrics).
- [ ] User creates v2 `.env` (paper Alpaca keys + LLM key). Verify v2 journal is separate.
- **Gate:** v2 runs `trades-ai run --once --dry-run` exactly like v1.

### Phase 1 — Tool layer
- [x] Implement `tools/` per Section 6 (market snapshot + regime label first).
- [x] Point-in-time tests: tools never see future bars/headlines.
- **Gate:** tool unit tests green; each tool's output stable/deterministic for fixed inputs. ✅ 2026-12-09 — 33 tool tests + full suite 199 passed in v2; live adapter smoke test OK.

### Phase 2 — AI decision layer (no execution)
- [x] `ai/` client + prompt + schema/grounding validation; fake-LLM test fixtures.
- [x] Injection fixtures: headlines containing instructions must not change the action allowlist result.
- [x] Fail-closed tests: timeout / garbage JSON / uncited prices → `NO_TRADE`.
- **Gate:** validation test suite green; v1's 166 tests still green. ✅ 2026-12-09 — 28 AI tests (client/prompt/decision) + full v2 suite 227 passed; live packet→LLM→validated decision smoke OK (no execution).

### Phase 3 — Shadow mode integration
- [x] `ai:` config section (`mode: off|shadow|paper`, default `off`);
      scheduler integration behind the flag. Shadow logs `ai_decision` journal events
      (model, prompt version, decision, confidence, evidence IDs, tool-snapshot hash) and
      trades nothing extra; v1 strategies keep trading paper as the live control.
- [x] Daily report gains an AI shadow section.
- **Gate:** ≥1 week of shadow decisions logged with zero impact on baseline execution
  (same orders as v1 dry-run expectations). 🔄 In progress — implementation + zero-impact
  tests + live scheduler smoke verified 2026-12-09 (13 shadow tests; full v2 suite 240 passed).
  The 1-week observation clock starts when `ai.mode: shadow` is enabled in normal runs
  (shipped config currently `off`); transient provider 503s journal as rejected NO_TRADEs
  (fail-closed) and are distinguishable from model NO_TRADEs via `accepted`.

### Phase 4 — Shadow evaluation  ← the go/no-go gate for AI execution
- [x] `trades-ai ai-eval` report: hypothetical P&L of AI-selected trades (existing cost
      model: 5bps slippage, 10bps crypto fee; next-bar fill model), expectancy_R, PF,
      max DD, calibration by confidence band, agreement rate vs baseline,
      per-asset-class breakdown (stocks and crypto never pooled).
      ✅ 2026-12-09 — implemented in `ai/eval.py` (+ CLI wired); simulation mirrors engine
      rules (signal-bar stop, next-open fill, stop-then-signal exit); 12 eval tests +
      full v2 suite 252 passed; live CLI on current journal (3 smoke decisions) correctly
      reports INSUFFICIENT_DATA. Gate compares per-class expectancy vs trade-weighted
      baseline-card blends (stocks ≈ +0.206R, crypto ≈ +0.312R).
- [ ] **Promote only if:** ≥60 hypothetical closed trades AND ≥4 weeks of shadow data AND
      expectancy > 0 AND PF ≥ 1.15 AND max DD < 10% AND AI-selected expectancy beats
      baseline all-trades expectancy AND high-confidence (≥0.7) expectancy > low-confidence.
      🔄 Pending shadow accumulation (clock starts when `ai.mode: shadow` is enabled in normal runs).
- [ ] If the gate fails: keep the AI in shadow (or off). Baseline bot continues. No shame,
      no capital lost — the experiment answered the question.

### Phase 5 — Paper execution
- [x] `ai.mode: paper`: ENTER only from the approved menu; EXIT allowed for AI-opened
      positions; deterministic stops always placed; AI cannot widen stops, add size,
      override daily halt / max positions / 1% risk.
      ✅ 2026-12-09 — implemented in `ai/execution.py` (RiskManager.size + daily-halt
      re-check, market-open gate for stocks, held/open-order/duplicate-coid skips,
      DRYRUN- prefixed dry entries, AI entries journaled source=ai so baseline
      protection/exit logic owns their stops); 13 execution tests + full suite 265 passed.
- [x] Discord alerts for AI entries/exits/rejections.
      ✅ via cycle action prefixes (submitted/exited/order failed/WARNING risk-rejected;
      model-side rejections stay journal-only to avoid alert spam during outages).
- **Gate:** existing GO-LIVE checklist on v2 paper results — 3 months, 60+ closed trades,
  expectancy > 0, DD < 10%, zero risk violations, report fully explainable.
  🔄 Pending: requires Phase 4 gate pass first, then `ai.mode: paper` in normal runs.
  Live smokes 2026-12-09 journaled paper decisions correctly fail-closed during a
  provider 503 window (execution=not_attempted); accepted-decision execution is
  covered by tests and earlier live accepted decisions through the same decide().

### Phase 6 — Regime-adaptive parameter selection
- [x] Pre-backtested parameter grid (e.g. lookback 20/55, ATR mult 1.5/2.0/2.5);
      AI selects among proven settings per regime. Still no invented parameters.
      ✅ 2026-12-09 — grid backtested live into `PARAMETER_GRID.md` (30 cells, 29 gate-enabled;
      only breakout QQQ lookback55_atr1.5 disabled). Decision schema gained validated
      `parameter_set` (unproven label -> NO_TRADE); prompt renders proven sets with
      regime-segment expectancy; execution applies selected lookback/ATR to the stop and
      journals parameters; scheduler planned exits honor journaled parameters; ai-eval
      simulation applies selected parameters. 9 Phase 6 tests + full suite 274 passed.
      Caveat: regime segments are tiny-n (lookback55 cells: 7-13 trades) - context only;
      overall gate remains the hard requirement and shadow evaluation judges choices forward.

### Phase 7 — Weekly offline learning loop
- [x] Weekly review report (AI drafts insights from journal + eval); proposed config/prompt
      changes require backtest evidence + human approval + reviewed commit.
      ✅ 2026-12-09 — `trades-ai ai-review` (`ai/review.py`): deterministic findings
      (gate progress, rejection storms, calibration inversion, class-vs-baseline,
      parameter concentration) + numbered proposals with backtest-required flags;
      optional AI draft narrative is numbers-checked against the deterministic text
      and omitted on any failure. Nothing applies proposals automatically — approval
      is an explicit human decision + reviewed commit. 10 review tests + full suite
      284 passed; live run wrote reports/ai-review-2026-12-09.md (verdict
      INSUFFICIENT_DATA, draft unavailable during provider outage, deterministic
      findings intact). Eval outcomes now also carry parameter_set.

### Phase 8 — Live (only if all gates pass)
- [x] Readiness machinery: `trades-ai go-live-check` (`ai/golive.py`) verifies every
      GO-LIVE item from journal evidence (shadow verdict/sample, 90-day paper span,
      60+ AI fills joined to source=ai entries with reconstructed R expectancy,
      drawdown < 10%, zero stop_unprotected, live switches still off). Broker already
      refuses live without hand-set ALPACA_LIVE_CONFIRM=I_UNDERSTAND. ✅ 2026-12-09 —
      8 checker tests + full suite 292 passed; live run on current journal: NOT READY
      (0 shadow closed trades, 0 AI paper fills, 0.1-day journal span; safety checks pass).
- [ ] 10% of intended capital, 3 months; scale only if live expectancy remains positive
      and DD < 10%. Kill switch: stop the process (unchanged).
      🔄 Blocked on gates by design: Phase 4 PROMOTE_CANDIDATE, then Phase 5 paper
      (3 months / 60+ executed trades). Manual flip sequence is printed by go-live-check.

## 9. Testing plan

- Per-tool unit tests (deterministic outputs; point-in-time correctness).
- Decision validation tests: allowlist, citation, grounding, confidence bounds.
- Adversarial tests: prompt-injection headlines; malformed/oversized LLM replies;
  LLM timeout/unreachable → NO_TRADE.
- Integration: shadow-mode dry-run cycle with fake LLM; journal event assertions;
  dedup (coid) behaviour unchanged for AI-triggered orders.
- Regression: full v1 suite (166 tests) green in v2 after scaffolding and after each phase.
- Eval honesty tests: hypothetical-P&L uses only post-decision bars; costs applied.

## 10. Security and operations

- Secrets isolation: broker keys never enter prompts/context; LLM keys only in v2 `.env`;
  journal/report payloads never contain keys; `.env` backups remain gitignored.
- Spend guardrails: max LLM calls/day + per-call timeout in config; candidates-only invocation.
- Kill switches: `ai.mode: off` config, plus existing process-stop kill switch.
- Reproducibility: prompt version + model + tool-snapshot hash logged per decision,
  so any historical decision can be audited and replayed.
- Known limitation (accepted): historical LLM "backtests" are contaminated by the model's
  training-data knowledge — hence shadow/forward evaluation only, never promoted on replay.

## 11. Risks and mitigations

| Risk | Mitigation |
|---|---|
| AI over-filters (too few trades, misses winners) | Phase 4 gate compares selected vs all-trades expectancy and trade count |
| Confident-but-wrong decisions | Calibration gate by confidence band; fail-closed validation |
| Prompt injection via news | Data-only treatment, hazard backstop, action allowlist bounds impact |
| Model/provider drift mid-run | Prompt+model version pinned in journal; config-controlled |
| Complexity bugs in new layer | Phased gates, tests, v1 untouched until promotion decision |
| Cost creep | Candidate-only calls, small default model, daily call cap |
| False confidence from thin samples | Hard minimums (60 trades / 4 weeks shadow; 3 months paper) before promotion |

## 12. Out of scope

Live trading in v1–v5 • AI-set position sizes • free-form/invented strategies •
margin, leverage, shorting, options • trading on Pelosi/congress disclosures as signals
(context only, if ever) • online learning / self-modifying prompts • guaranteed-profit claims.

## 13. Recommended defaults (decisions already reflected above)

| Decision | Default |
|---|---|
| AI scope v1 | Selector/veto over existing proven strategies + NO_TRADE |
| Markets | Both (existing universe), evaluated separately |
| Autonomy end-state | Full auto within deterministic risk limits, after gates; humans approve promotions only |
| Model | Small structured-output model; escalate on evidence |
| Promotion | Merge back / replace v1 / discard — decided by Phase 4–5 data |

## 14. First build session checklist (after switching out of Plan mode)

1. Create `C:\Users\HP\Desktop\trades-ai\trades-a1v2\` and copy this plan in as `PLAN.md`.
2. Scaffold v2 from v1 code; separate `.venv`, `.env` (user-entered paper keys), journal.
3. Run Phase 0 gate (dry-run + full test suite green).
4. Implement Phase 1 tools with tests.
5. Implement Phase 2 AI layer with validation/adversarial/fail-closed tests.
6. Implement Phase 3 shadow mode; run ≥1 week; then Phase 4 evaluation gate.

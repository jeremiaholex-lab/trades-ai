# Parameter grid — pre-backtested sets the AI may select (Phase 6)

Generated: 2026-12-09 via trades_ai.tools.parameter_grid.compute_parameter_cards (3-year daily bars, Alpaca IEX stocks / crypto, 1% risk, engine costs).

A set is **proven** for a symbol only when its overall row passes the v1 gate
(trades >= 1, expectancy_R > 0, max drawdown < 25%) — Enabled=yes. Regime-segment
expectancy (snapshot regime at each trade's signal bar) is context for per-regime
selection; segment samples are small, so segments never override the overall gate.
Default set: `lookback20_atr2` (the v1/v2 baseline configuration).

| Strategy | Symbol | Parameter set | Lookback | ATR mult | Trades | Win rate | Expectancy | Profit factor | Max DD | Return | Enabled | Regime expectancy |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| breakout | SPY | lookback20_atr1.5 | 20 | 1.5 | 20 | 45.0% | +0.159 | 1.26 | 7.03% | +3.02% | yes | HIGH_VOL +1.272 (n=4); RANGE -0.120 (n=16) |
| breakout | SPY | lookback20_atr2 | 20 | 2 | 20 | 45.0% | +0.148 | 1.35 | 4.53% | +2.87% | yes | HIGH_VOL +1.031 (n=4); RANGE -0.072 (n=16) |
| breakout | SPY | lookback20_atr2.5 | 20 | 2.5 | 19 | 47.4% | +0.219 | 1.85 | 3.48% | +4.17% | yes | HIGH_VOL +0.829 (n=4); RANGE +0.057 (n=15) |
| breakout | SPY | lookback55_atr1.5 | 55 | 1.5 | 12 | 33.3% | +0.188 | 1.23 | 4.46% | +2.02% | yes | HIGH_VOL +0.739 (n=2); RANGE -0.840 (n=7); TREND_UP +2.219 (n=3) |
| breakout | SPY | lookback55_atr2 | 55 | 2 | 10 | 40.0% | +0.223 | 1.34 | 3.54% | +2.10% | yes | HIGH_VOL +0.361 (n=2); RANGE -0.677 (n=5); TREND_UP +1.631 (n=3) |
| breakout | SPY | lookback55_atr2.5 | 55 | 2.5 | 9 | 44.4% | +0.334 | 1.71 | 3.19% | +2.95% | yes | HIGH_VOL +0.320 (n=2); RANGE -0.848 (n=4); TREND_UP +1.918 (n=3) |
| breakout | QQQ | lookback20_atr1.5 | 20 | 1.5 | 19 | 31.6% | +0.074 | 1.07 | 7.85% | +1.01% | yes | HIGH_VOL +1.934 (n=2); RANGE -0.265 (n=14); TREND_UP +0.419 (n=3) |
| breakout | QQQ | lookback20_atr2 | 20 | 2 | 17 | 41.2% | +0.175 | 1.31 | 3.61% | +2.79% | yes | HIGH_VOL +1.541 (n=2); RANGE -0.149 (n=12); TREND_UP +0.563 (n=3) |
| breakout | QQQ | lookback20_atr2.5 | 20 | 2.5 | 17 | 41.2% | +0.208 | 1.55 | 2.73% | +3.45% | yes | HIGH_VOL +1.281 (n=2); RANGE -0.053 (n=12); TREND_UP +0.536 (n=3) |
| breakout | QQQ | lookback55_atr1.5 | 55 | 1.5 | 13 | 15.4% | -0.169 | 0.76 | 9.54% | -2.42% | **no** | RANGE -0.921 (n=9); TREND_UP +1.524 (n=4) |
| breakout | QQQ | lookback55_atr2 | 55 | 2 | 9 | 33.3% | +0.245 | 1.35 | 6.46% | +2.05% | yes | RANGE -0.957 (n=6); TREND_UP +2.649 (n=3) |
| breakout | QQQ | lookback55_atr2.5 | 55 | 2.5 | 8 | 50.0% | +0.300 | 1.56 | 4.09% | +2.32% | yes | RANGE -0.775 (n=5); TREND_UP +2.092 (n=3) |
| breakout | AAPL | lookback20_atr1.5 | 20 | 1.5 | 15 | 46.7% | +0.426 | 1.77 | 6.26% | +6.24% | yes | HIGH_VOL +2.877 (n=2); RANGE -0.249 (n=10); TREND_UP +1.043 (n=3) |
| breakout | AAPL | lookback20_atr2 | 20 | 2 | 15 | 46.7% | +0.318 | 1.81 | 4.74% | +4.69% | yes | HIGH_VOL +2.278 (n=2); RANGE -0.216 (n=10); TREND_UP +0.791 (n=3) |
| breakout | AAPL | lookback20_atr2.5 | 20 | 2.5 | 14 | 57.1% | +0.291 | 1.91 | 3.32% | +4.03% | yes | HIGH_VOL +1.779 (n=2); RANGE -0.162 (n=10); TREND_UP +1.064 (n=2) |
| breakout | AAPL | lookback55_atr1.5 | 55 | 1.5 | 8 | 25.0% | +0.312 | 1.36 | 5.99% | +2.28% | yes | HIGH_VOL +0.738 (n=2); RANGE +0.763 (n=4); TREND_UP -1.016 (n=2) |
| breakout | AAPL | lookback55_atr2 | 55 | 2 | 8 | 25.0% | +0.119 | 1.14 | 5.76% | +0.80% | yes | HIGH_VOL +0.570 (n=2); RANGE +0.437 (n=4); TREND_UP -0.968 (n=2) |
| breakout | AAPL | lookback55_atr2.5 | 55 | 2.5 | 8 | 25.0% | +0.008 | 0.99 | 4.79% | -0.04% | yes | HIGH_VOL +0.483 (n=2); RANGE +0.217 (n=4); TREND_UP -0.883 (n=2) |
| crypto_momentum | BTC/USD | lookback20_atr1.5 | 20 | 1.5 | 22 | 36.4% | +0.609 | 2.00 | 5.92% | +13.36% | yes | RANGE -0.199 (n=10); TREND_UP +1.283 (n=12) |
| crypto_momentum | BTC/USD | lookback20_atr2 | 20 | 2 | 22 | 36.4% | +0.367 | 1.65 | 5.15% | +7.84% | yes | RANGE -0.263 (n=10); TREND_UP +0.891 (n=12) |
| crypto_momentum | BTC/USD | lookback20_atr2.5 | 20 | 2.5 | 22 | 36.4% | +0.269 | 1.56 | 4.48% | +5.72% | yes | RANGE -0.308 (n=10); TREND_UP +0.749 (n=12) |
| crypto_momentum | BTC/USD | lookback55_atr1.5 | 55 | 1.5 | 8 | 50.0% | +2.121 | 5.32 | 5.89% | +17.76% | yes | RANGE +4.035 (n=3); TREND_UP +0.972 (n=5) |
| crypto_momentum | BTC/USD | lookback55_atr2 | 55 | 2 | 7 | 57.1% | +1.932 | 7.16 | 3.87% | +14.07% | yes | RANGE +4.994 (n=2); TREND_UP +0.707 (n=5) |
| crypto_momentum | BTC/USD | lookback55_atr2.5 | 55 | 2.5 | 7 | 57.1% | +1.527 | 6.47 | 3.32% | +11.02% | yes | RANGE +4.027 (n=2); TREND_UP +0.527 (n=5) |
| crypto_momentum | ETH/USD | lookback20_atr1.5 | 20 | 1.5 | 20 | 35.0% | +0.421 | 1.66 | 7.05% | +8.26% | yes | HIGH_VOL -1.017 (n=1); RANGE +0.089 (n=6); TREND_UP +0.685 (n=13) |
| crypto_momentum | ETH/USD | lookback20_atr2 | 20 | 2 | 19 | 36.8% | +0.249 | 1.41 | 6.14% | +4.52% | yes | HIGH_VOL -1.013 (n=1); RANGE -0.095 (n=6); TREND_UP +0.526 (n=12) |
| crypto_momentum | ETH/USD | lookback20_atr2.5 | 20 | 2.5 | 19 | 36.8% | +0.116 | 1.20 | 5.22% | +2.01% | yes | HIGH_VOL -1.010 (n=1); RANGE -0.148 (n=6); TREND_UP +0.342 (n=12) |
| crypto_momentum | ETH/USD | lookback55_atr1.5 | 55 | 1.5 | 7 | 71.4% | +1.893 | 7.23 | 6.71% | +13.77% | yes | RANGE +1.761 (n=1); TREND_UP +1.915 (n=6) |
| crypto_momentum | ETH/USD | lookback55_atr2 | 55 | 2 | 7 | 71.4% | +1.359 | 5.53 | 5.41% | +9.76% | yes | RANGE +1.332 (n=1); TREND_UP +1.364 (n=6) |
| crypto_momentum | ETH/USD | lookback55_atr2.5 | 55 | 2.5 | 7 | 71.4% | +1.075 | 5.21 | 4.59% | +7.67% | yes | RANGE +1.071 (n=1); TREND_UP +1.076 (n=6) |

Proven (enabled) sets: 29 of 30 cells.

## How selection works

- The AI may choose `parameter_set` per ENTER only from Enabled=yes rows for
  that exact strategy+symbol (validator-enforced; unproven labels -> NO_TRADE).
- Regime-segment columns inform the choice per current regime; the overall
  gate remains the hard requirement (segments can be tiny-n noise).
- No values outside this grid may be selected or executed. New grid cells
  require a fresh backtest run recorded here first.

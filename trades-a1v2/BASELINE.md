# Baseline strategy cards (control group for trades-a1v2)

Re-run on **2026-12-09** from the v1 repo root (HEAD `1a43008`) with:

```
trades-ai backtest --strategy <strategy> --symbol <symbol> --years 3
```

3 years of Alpaca daily bars (IEX for stocks), 1% risk per trade, engine charges
5 bps slippage and 10 bps crypto fees, stops can gap through. Win rate counts
`pnl > 0` trades only (breakeven counts as a loss) — see `backtest/metrics.py`.

| Strategy | Symbol | Trades | Win rate | Expectancy (R) | Profit factor | Max DD % | Return % | Enabled (gate) |
|---|---|---|---|---|---|---|---|---|
| breakout | SPY | 20 | 45.0% | +0.148 | 1.35 | 4.53 | +2.87 | yes |
| breakout | QQQ | 17 | 41.2% | +0.175 | 1.31 | 3.61 | +2.79 | yes |
| breakout | AAPL | 15 | 46.7% | +0.318 | 1.81 | 4.74 | +4.69 | yes |
| pullback | SPY | 20 | 25.0% | −0.116 | 0.74 | 6.85 | −2.22 | **no** |
| crypto_momentum | BTC/USD | 22 | 36.4% | +0.367 | 1.65 | 5.15 | +7.84 | yes |
| crypto_momentum | ETH/USD | 19 | 36.8% | +0.249 | 1.41 | 6.14 | +4.52 | yes |

## Comparison vs. the v1 README table

- All five **enabled** rows reproduce the README values (rounding only).
- `pullback` SPY differs from the README snapshot (was 30.0% / −0.06R / PF 0.85 /
  −1.2%): on the rolled-forward 3-year window it is now 25.0% / −0.116R / PF 0.74 /
  −2.22% — worse, and still correctly **disabled** either way.

## How v2 must use this

- **Approved v1/v2 menu:** `breakout` (stocks), `crypto_momentum` (crypto), plus `NO_TRADE`.
  `pullback` stays out until separately re-proven per symbol.
- Blended enabled win rate: breakout 23/52 = 44.2%, crypto_momentum 15/41 = 36.6%,
  combined 38/93 ≈ 40.9% (small samples — treat as indicative, not precise).
- The Phase 4 shadow gate compares AI-selected trades against **these** baseline cards
  on forward data. Historical replay of the LLM is not used for promotion (training-data
  lookahead contamination); only forward shadow/paper results count.
- v1 has 0 closed paper trades locally so far — neither system is yet proven at scale.
  That is precisely what the forward measurement period is for.

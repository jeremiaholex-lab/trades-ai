# Go-live checklist

Live trading is off by default. Turning it on takes two deliberate steps, and
both of them are yours, not the bot's.

## The gate

Every line must be true before `mode: live` is set in `config/settings.yaml`.

- [ ] **3+ months of paper trading**, uninterrupted, on the same config.
- [ ] **60+ closed trades** in the paper journal.
- [ ] **Positive expectancy** in paper: `expectancy_r > 0` over the whole period.
- [ ] **Max drawdown under 10%** in paper.
- [ ] **Backtests still positive** for every enabled strategy, with max drawdown
      under 25%.
- [ ] **Zero risk-limit violations** in the journal: no trade ever exceeded 1%,
      no entry ever happened after the daily halt, no position ever lacked a stop.
- [ ] **The report explains every trade** in language you understand. If you
      cannot explain why the bot bought something, do not fund it.

## Flipping it on

1. Edit `config/settings.yaml`: `mode: live`.
2. Set the live keys in `.env` (`ALPACA_API_KEY`, `ALPACA_SECRET_KEY` from the
   live account, not paper).
3. Set the confirmation by hand in your shell:

   ```powershell
   $env:ALPACA_LIVE_CONFIRM = "I_UNDERSTAND"
   ```

   The bot refuses to construct a live broker without this. It never sets it
   itself.

## Start small

- [ ] Fund with **10% of your intended capital**, not all of it.
- [ ] Run for **3 months** at that size.
- [ ] Scale up only if live expectancy is still positive and drawdown is under
      10%.

## Kill switch

Stop the process. That is the kill switch: no process, no new orders. Open
positions keep their stops (stocks hold a GTC OTO stop leg at the broker, and the
runner journals `stop_unprotected` if it ever finds one missing; crypto
stops need the runner alive, so close crypto positions manually before stopping
for an extended period).

## What would make this a failure

- Going live before the paper gate.
- Raising position size after a losing streak.
- Disabling the daily halt because "it missed a good trade".
- Adding strategies that have not passed the backtest gate.
- Hiding a bad month from yourself in the report.

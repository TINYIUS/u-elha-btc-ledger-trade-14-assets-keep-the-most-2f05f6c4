# BTC Ledger bot

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/TINYIUS/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/TINYIUS/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

A make.fun entry for `u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4`: "BTC Ledger: Trade 14 Assets, Keep the Most BTC". A 72-candle (18h) momentum trend-follower that starts with 1 BTC of paper money and trades ETH, SOL and RAY against BTC on 15-minute candles, paying a 0.3% fee per trade. It enters when an asset's 72-step log return tops +2.0% with a positive 12-step return (buy 35% of total holdings), exits on trend reversal or a 5% trailing stop, and a drawdown guard liquidates everything at 2% below the equity peak. Score = final BTC × (1 − worst drawdown).

On the practice window (2026-12-01 → 2026-12-04, 288 steps) it scores 1.024140 (final 1.044347 BTC, worst drawdown 1.935%, 5 trades), vs 1.000000 for hold and 0.620892 for the kit's momentum baseline (440 trades, 0.23 BTC in fees). Full numbers in `backtest-results.md`; strategy write-up in `STRATEGY.md`.

## Run it

```sh
node main.ts
```

One file, no dependencies, no imports — erasable TypeScript, runs as-is on Node 22 (the grader runs `node /bot/main.ts`). It reads JSON candle lines on stdin and answers each with exactly one JSON decision line on stdout (`{"action":"hold"}` or `{"action":"buy","pct":N}` / `{"action":"sell","pct":N}`), then exits at end of input.

## Prize bands

1st $30 · 2nd $14 · 3rd $6 (total $50 in USDC).

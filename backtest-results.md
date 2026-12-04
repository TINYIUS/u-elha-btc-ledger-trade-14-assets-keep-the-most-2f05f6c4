# Backtest results

Score = final BTC × (1 − worst drawdown), computed with exact integer
arithmetic per the house `ledger.ts` engine (fees 0.3% per trade, fills at
the next candle's open, equity marked at latest closes). All numbers below
were produced by `backtest.py` (exact engine port) and cross-checked by
`validate_bot.py` (the real `main.ts` piped through the same engine) and by
the kit's own `grade-local`.

Dataset: practice window 2026-12-01T00:15Z → 2026-12-04T00:00Z, 288 steps of
15 minutes, ETH/SOL/RAY quoted in BTC, no gaps (864 lines). The final window
(2026-12-11 → 2026-12-14) is recorded after entries close, so these numbers
describe the practice window only.

## Practice window — main comparison

| Strategy | Final BTC | Worst DD | Score | Trades | Fees (BTC) |
|---|---:|---:|---:|---:|---:|
| **This bot (final)** | **1.044347** | **1.935%** | **1.024140** | **5** | 0.008151 |
| Hold (never trade) | 1.000000 | 0.000% | 1.000000 | 0 | 0.000000 |
| Momentum baseline (kit) | 0.787967 | 21.203% | 0.620892 | 440 | 0.232408 |
| Buy-and-hold 34/33/33 | 1.081750 | 2.451% | 1.055240 | 3 | 0.006255 |

The momentum baseline loses because it trades 440 times: 0.23 BTC of fees
alone, plus 21% drawdown. The bot's 5 trades: RAY buy step 125, RAY sell
step 189, ETH buy step 230, RAY buy step 234, SOL buy step 247 (29% —
cash-limited) — it sits in BTC through the choppy first half and rides the
late rally.

Reproduce with: `python3 backtest.py --strategy final|hold|momentum|buyhold`
and `python3 validate_bot.py`.

## Kit's own grader (grade-local, process driver)

```
node <kit>/cli/makefun.mjs grade-local --kit <kit> --bot . --driver process
score     1024139935669 pBTC
final BTC 1044347234234 pBTC, worst drawdown 19349 millionths
trading   5 trades (ETH 1, SOL 1, RAY 3), 0 of 864 decisions rejected,
          fees 8151433681 pBTC
bar       met (trades ok)
L1 regrade reproduced byte for byte
```

Score, final, drawdown and trade counts match the local backtester exactly.
(The result_sha256 differs from the server's only because this machine runs
Node v24.22.1 vs the grader's v26.13.1; the entry itself runs on Node 22 on
the server. `eligible: ranked yes` — the transcript gate runs at submission.)

## Stress windows — why not buy-and-hold

The final window's regime is unknown, so the strategy was also tested on
three synthetic windows built from the practice data:

| Window | This bot — score (final / DD / trades) | Buy-and-hold — score (final / DD / trades) |
|---|---|---|
| Full (288 steps) | 1.024140 (1.044 / 1.9% / 5) | 1.055240 (1.082 / 2.5% / 3) |
| First half (chop) | 0.987030 (0.994 / 0.7% / 1) | 0.974859 (0.993 / 1.8% / 3) |
| Second half (rally) | 1.037482 (1.058 / 1.9% / 3) | 1.054203 (1.081 / 2.4% / 3) |
| Reversed (mirror image — a downtrend) | 0.970732 (0.985 / 1.5% / 2) | 0.824670 (0.917 / 10.1% / 3) |

Average across the four windows: this bot 1.0048 (worst 0.9707);
buy-and-hold 0.9773 (worst 0.8247). The bot gives up ~0.03 of score in a
rally to avoid ~0.15 in a fall.

## Parameter sensitivity (practice window, score)

Entry threshold (72-step return) and buy size sit on a plateau, not a spike:

| Entry | Buy 30% | Buy 35% | Buy 40% |
|---|---:|---:|---:|
| +1.5% | 0.9932 | 0.9869 | 0.9980 |
| +2.0% | 1.0208 | **1.0241** | 1.0182 |
| +2.5% | 1.0133 | 1.0146 | 1.0057 |

Trailing stop 5% vs 3%: 1.0241 vs 1.0232 (fewer stop-outs, 5 vs 7 trades).
The drawdown guard never fires on the practice window for the chosen config
(worst DD 1.935% < the 2% trigger), nor on the reversed window — the
0.9707 there comes from the trend filter keeping the bot in BTC. The guard
is insurance for the unseen final window: a sharp multi-asset fall that the
72-step exit is too slow to catch.
Full sweep history: `experiments.py`.

## Robustness checks (validate_bot.py)

- Determinism: two full runs give byte-identical answers; `grade-local`
  L1 regrade reproduced byte for byte.
- stderr: empty over all 864 lines.
- Missing candles: dropping every 7th line → score 1.030570, 5 trades;
  dropping every 3rd line → score 1.022306, 2 trades; no crash, no
  corrupted mirror (orders rejected for missing next candles are dropped,
  not assumed filled).
- Malformed input: empty lines, `not json`, missing keys, zero prices and a
  stray `{"action":"hold"}` line are all answered with a single hold each;
  exit code 0.
- Unterminated last line: answered, exit 0.

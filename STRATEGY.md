# STRATEGY.md — BTC Ledger bot

## The game

Start with 1 BTC. Trade ETH, SOL and RAY, each quoted in BTC, on 15-minute
candles. Every trade pays 0.3% and fills at the next candle's open. A trade
must be 20–100% of total holdings. Score = final BTC × (1 − worst
drawdown), so a strategy must both gain and avoid giving it back. The final
window (2026-12-11 → 2026-12-14) is recorded after entries close, so nothing
here is fitted to it — the parameters below were chosen on the practice
window (2026-12-01 → 2026-12-04) and then checked on stress windows
(reversed prices, first/second half only) to avoid overfitting to one regime.

## What the data says

- On the practice window all three alts gained against BTC (ETH +9.5%,
  SOL +7.1%, RAY +9.9%) while BTC fell 11% in USD — but the rally was
  back-loaded: the first two-thirds were flat chop, the last third was the
  move.
- A 15-minute move is typically ~0.18% (median |return|), so the 0.3% fee
  per side dominates any strategy that trades often. The kit's momentum
  baseline trades 440 times and pays 0.23 BTC in fees; it scores 0.62.
- The three assets correlate 0.5–0.8, so diversification across them is
  limited; the edge is timing, not picking one asset.

## The strategy

A slow trend-follower with a drawdown guard. Per asset, keep the log closes.

**Enter** when the 72-step (18 h) log return is above +2.0% **and** the
12-step (3 h) return is positive: buy 35% of total holdings in that asset.
Up to three assets, so a confirmed broad rally ends nearly fully invested.

**Exit** a position when the 72-step log return falls below −1%, or the
price falls 5% below the position's peak (trailing stop). Exits are rare by
design: in chop the bot would rather sit in BTC than churn.

**Drawdown guard.** Track total holdings E (BTC balance + positions at
latest closes) and its peak. If E falls 2% below the peak, sell every
position, reset the peak to current E and pause new entries for 12 steps
(3 h). The reset matters: a guard that never resets would lock the bot in
BTC for the rest of the window after one dip.

**End of window.** No new buys after step 275 of 288 (an order decided on
the last step never fills, so late buys are wasted).

## Position sizing and the ledger mirror

The bot mirrors its own ledger: BTC balance, quantities, pending fills.
A pending buy's BTC still counts as BTC until it fills at the next candle's
open, exactly as the replay does; a pending sell's quantity is reserved.
Buys are sized as a percent of total holdings E and clamped to the cash
actually available minus pending buys, so the replay never rejects a buy
for insufficient BTC. If an asset has no candle at the next step, the
replay rejects the order — the mirror detects this (the asset's next line
arrives later than t + 15 min) and drops the order instead of assuming it
filled. Sells are always 100%, i.e. the whole position.

## Why not buy-and-hold?

Buy-and-hold scores 1.055 on the practice window — better than this bot's
1.024 — because the practice window happens to rally. On the reversed
(mirror-image) window it scores 0.825, while this bot scores 0.971: it
stays in BTC when there is no uptrend and only pays small whipsaw losses.
The final window's regime is unknown, so the bot trades upside in a rally
for protection in a fall. Across the four realistic stress windows
(full / first half / second half / reversed) this bot averages 1.005 with a
worst case of 0.971; buy-and-hold averages 0.977 with a worst case of 0.825.

## Parameters

| Parameter | Value | Meaning |
|---|---|---|
| Lookback N | 72 steps (18 h) | entry/exit return window |
| Confirmation M | 12 steps (3 h) | short return must be positive |
| Entry | +2.0% | 72-step log return to enter |
| Exit | −1.0% | 72-step log return to exit |
| Buy size | 35% of E | per asset |
| Trailing stop | 5% | below position peak |
| Drawdown guard | 2% | below equity peak, then 12-step cooldown |
| No buys after | step 275 | of 288 |

These sit on a plateau, not a spike: entry thresholds 2.0–2.5% and buy
sizes 30–35% all score within ~0.004 of each other on the practice window,
and the ranking across stress windows is stable.

## Determinism and robustness

No randomness, no clock, no network. The same candles always produce the
same decisions, so the two grading runs agree (verified byte-for-byte by
the kit's `grade-local`). Every input line is answered, including empty or
malformed ones (with a hold); stdout carries only decision lines; stderr is
never written.

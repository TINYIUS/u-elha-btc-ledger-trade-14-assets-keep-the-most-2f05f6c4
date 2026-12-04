// BTC Ledger bot: 72-candle (18h) momentum trend-follower.
//
// Strategy (see STRATEGY.md for the full write-up):
//   - Per asset (ETH/SOL/RAY, quoted in BTC) keep the log closes. Enter when
//     the 72-step log return tops +2.0% and the 12-step return is positive:
//     buy 35% of total holdings. Exit when the 72-step return falls below
//     -1%, or the price drops 5% below the position's peak (trailing stop).
//   - A global drawdown guard liquidates every position when total holdings
//     fall 2% below their peak, resets the peak and pauses entries for 12
//     steps. No new buys after step 275 of the 288-step window (an order
//     decided on the last step never fills).
//   - The bot mirrors its own ledger (BTC balance, quantities, pending fills)
//     so it sizes buys against the cash it really has and never issues a buy
//     the replay would reject for insufficient BTC.
//
// The protocol (agent-fun/btc-ledger/v1), one JSON object per line each way:
//   - In: {"asset":"ETH","t":<close ms>,"open":"…","high":"…","low":"…","close":"…","volume":"0"}
//     Prices are decimal integer strings in pBTC per whole unit.
//   - Out: {"action":"hold"} | {"action":"buy","pct":N} | {"action":"sell","pct":N}, N 20..100.
//   - Every line is answered, an empty or unreadable one with a hold; nothing
//     but the decision lines goes to stdout (no logging at all).
//
// Deterministic: no randomness, no clock, no network; the same candles always
// give the same decisions, so the two grading runs agree.
//
// Laid out like an entrant's repository: the grader runs `node /bot/main.ts`
// with this directory mounted at /bot. One file, no import, erasable
// TypeScript (node 22 runs it as it is).

const STEP_MS = 15 * 60_000;
const START_PBTC = 1_000_000_000_000;
const FEE = 0.997; // 0.3% per trade

// Strategy parameters (chosen on the practice window, see backtest-results.md).
const MOM_N = 72; // 18h lookback for the entry/exit return
const MOM_M = 12; // 3h confirmation return
const ENTRY = 0.02; // enter when the 72-step log return tops +2.0%
const EXIT = -0.01; // exit when the 72-step log return falls below -1%
const TARGET_PCT = 35; // buy 35% of total holdings per asset
const STOP_PCT = 0.05; // trailing stop: 5% below the position's peak
const GUARD = 0.02; // drawdown guard: liquidate at 2% below the equity peak
const COOLDOWN = 12; // steps to pause entries after the guard fires
const NO_BUY_AFTER = 275; // steps of the 288-step window

const HOLD = '{"action":"hold"}\n';

/** One asset's signal state. */
interface AssetState {
  closes: number[]; // log closes, one per candle seen
  peak: number; // peak log price while holding (trailing stop reference)
  coolUntil: number; // no entries before this step (guard cooldown)
}

const states = new Map<string, AssetState>();

// --- the bot's mirror of its own ledger (floats: sizing only) ---
let btc = START_PBTC; // BTC balance, pBTC
const qty = new Map<string, number>(); // units held per asset
const latest = new Map<string, number>(); // latest close, pBTC per unit
interface Pending {
  asset: string;
  side: 'buy' | 'sell';
  amount: number; // buy: spend in pBTC; sell: quantity in units
  t: number; // t of the line the order was decided on
}
let pending: Pending[] = [];
let peakEquity = START_PBTC;
let step = 0;
let lastT = -1;

function stateFor(asset: string): AssetState {
  let s = states.get(asset);
  if (s === undefined) states.set(asset, (s = { closes: [], peak: 0, coolUntil: -1 }));
  return s;
}

/** Total holdings E: BTC balance plus positions at their latest closes. */
function equity(): number {
  let e = btc;
  for (const [a, q] of qty) {
    if (q > 0) e += q * (latest.get(a) ?? 0);
  }
  return e;
}

function waitingBuys(): number {
  let s = 0;
  for (const p of pending) if (p.side === 'buy') s += p.amount;
  return s;
}

function hasPending(asset: string, side: 'buy' | 'sell'): boolean {
  return pending.some((p) => p.asset === asset && p.side === side);
}

/**
 * Settle this asset's pending orders against the line just received. An
 * order fills at this candle's open only when this is the very next step
 * (t == decided t + 15 min); when the asset had no candle at the next step
 * the replay rejected it (no_candle) and the mirror drops it, unchanged.
 */
function settle(asset: string, t: number, open: number): void {
  const keep: Pending[] = [];
  for (const p of pending) {
    if (p.asset !== asset) {
      keep.push(p);
      continue;
    }
    if (t === p.t + STEP_MS) {
      if (p.side === 'buy') {
        const q = (p.amount * FEE) / open;
        btc -= p.amount;
        qty.set(asset, (qty.get(asset) ?? 0) + q);
      } else {
        btc += p.amount * open * FEE;
        const left = (qty.get(asset) ?? 0) - p.amount;
        qty.set(asset, left > 1e-9 ? left : 0);
      }
    }
    // t > p.t + STEP_MS: rejected, drop silently. t < p.t + STEP_MS: impossible.
  }
  pending = keep;
}

/** Buy pct% of total holdings in this asset, clamped to the cash available. */
function buy(asset: string, t: number, pct: number): string {
  const e = equity();
  pct = Math.max(20, Math.min(100, Math.round(pct)));
  let spend = (e * pct) / 100;
  const avail = btc - waitingBuys();
  if (spend > avail) {
    spend = avail;
    pct = Math.floor((spend / e) * 100);
    if (pct < 20) return HOLD;
  }
  pending.push({ asset, side: 'buy', amount: spend, t });
  return `{"action":"buy","pct":${pct}}\n`;
}

/** Sell the whole position in this asset. */
function sellAll(asset: string, t: number): string {
  const q = qty.get(asset) ?? 0;
  if (q <= 0 || hasPending(asset, 'sell')) return HOLD;
  pending.push({ asset, side: 'sell', amount: q, t });
  return '{"action":"sell","pct":100}\n';
}

/**
 * The decision for one candle line. An unreadable line (never sent by the
 * replay: not JSON, a price that is not a decimal integer string) is
 * answered hold, so the bot stays in lockstep whatever comes.
 */
function decide(line: string): string {
  let c: { asset?: unknown; t?: unknown; open?: unknown; close?: unknown };
  try {
    c = JSON.parse(line);
  } catch {
    return HOLD;
  }
  if (c === null || typeof c !== 'object') return HOLD;
  const { asset, t, open, close } = c;
  if (
    typeof asset !== 'string' ||
    !Number.isSafeInteger(t) ||
    typeof open !== 'string' ||
    typeof close !== 'string' ||
    !/^[0-9]{1,20}$/.test(open) ||
    !/^[0-9]{1,20}$/.test(close)
  ) {
    return HOLD;
  }
  const a = asset as string;
  const tt = t as number;
  const o = Number(BigInt(open as string));
  const cl = Number(BigInt(close as string));
  if (!(o > 0) || !(cl > 0)) return HOLD;

  if (tt !== lastT) {
    step += 1;
    lastT = tt;
  }
  const s = stateFor(a);
  settle(a, tt, o);
  latest.set(a, cl);
  const lc = Math.log(cl);
  s.closes.push(lc);
  const holding = (qty.get(a) ?? 0) > 0;
  if (holding && lc > s.peak) s.peak = lc;

  const e = equity();
  if (e > peakEquity) peakEquity = e;

  // Drawdown guard: liquidate everything, reset the peak, cool off.
  if (e < peakEquity * (1 - GUARD)) {
    peakEquity = e;
    for (const st of states.values()) st.coolUntil = step + COOLDOWN;
    if (holding) return sellAll(a, tt);
    return HOLD;
  }

  const n = s.closes.length;
  if (holding) {
    const rN = n > MOM_N ? lc - s.closes[n - MOM_N - 1]! : 0;
    if (rN < EXIT || s.peak - lc > STOP_PCT) return sellAll(a, tt);
    return HOLD;
  }

  // Flat: consider an entry.
  if (step > NO_BUY_AFTER || step < s.coolUntil || n <= MOM_N) return HOLD;
  let held = 0;
  for (const q of qty.values()) if (q > 0) held += 1;
  if (held >= 3) return HOLD;
  const rN = lc - s.closes[n - MOM_N - 1]!;
  const rM = lc - s.closes[n - MOM_M - 1]!;
  if (rN > ENTRY && rM > 0) {
    const need = TARGET_PCT / 100 - ((qty.get(a) ?? 0) * cl) / e;
    if (need <= 0) return HOLD;
    const d = buy(a, tt, need * 100);
    if (d !== HOLD) s.peak = lc;
    return d;
  }
  return HOLD;
}

async function* stdinLines(): AsyncGenerator<string> {
  let rest: Buffer = Buffer.alloc(0);
  for await (const chunk of process.stdin as AsyncIterable<Buffer>) {
    rest = rest.length === 0 ? chunk : Buffer.concat([rest, chunk]);
    for (let nl = rest.indexOf(0x0a); nl !== -1; nl = rest.indexOf(0x0a)) {
      yield rest.subarray(0, nl).toString('utf8');
      rest = rest.subarray(nl + 1);
    }
  }
  if (rest.length > 0) yield rest.toString('utf8');
}

for await (const line of stdinLines()) {
  // Wait for the pipe to take the answer before reading on: one line out per line in, in lockstep.
  if (!process.stdout.write(decide(line))) {
    await new Promise<void>((resolve) => process.stdout.once('drain', resolve));
  }
}

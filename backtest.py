#!/usr/bin/env python3
"""Exact backtester for the btc-ledger/v1 competition.

Replicates sim/btc-ledger/ledger.ts exactly: all amounts are Python ints
(pBTC / 10^-12 units), every division is a floor division, fees are 30 bps.
Loads the practice dataset (USD candles) and converts them to BTC-quoted
candles with the same formula as btcQuotedCandle.

Usage:
  python3 backtest.py [--dataset DIR] [--strategy NAME] [--params k=v ...]
                      [--list] [--walkforward]

Strategies live in this file so the sweep is reproducible; the real bot is
entry/main.ts and is validated end-to-end by piping it through this engine
(see validate_bot.py).
"""
import argparse
import gzip
import json
import math
import os
import sys

PBTC = 10 ** 12
START = PBTC
FEE_BPS = 30
BPS = 10_000
STEP_MS = 15 * 60_000
UNIVERSE = ["ETH", "SOL", "RAY"]


def value(qty, price):
    return (qty * price) // PBTC


def after_fee(x):
    return (x * (BPS - FEE_BPS)) // BPS


def load_quoted(dataset_dir):
    """Return steps: list of list of candles (dicts asset,t,o,h,l,c), in universe order."""
    def load(a):
        return [json.loads(l) for l in gzip.open(os.path.join(dataset_dir, "candles", a + ".ndjson.gz"), "rt")]
    btc = {r["t"]: r for r in load("BTC")}
    series = {}
    for a in UNIVERSE:
        rows = []
        for r in load(a):
            b = btc[r["t"]]
            o = int(r["o"]) * PBTC // int(b["o"])
            c = int(r["c"]) * PBTC // int(b["c"])
            h = max(o, c, int(r["h"]) * PBTC // int(b["l"]))
            l = min(o, c, int(r["l"]) * PBTC // int(b["h"]))
            rows.append({"asset": a, "t": r["t"], "o": o, "h": h, "l": l, "c": c})
        series[a] = {r["t"]: r for r in rows}
    ts = sorted(btc)
    steps = []
    for t in ts:
        step = [series[a][t] for a in UNIVERSE if t in series[a]]
        steps.append(step)
    return steps


def parse_decision(line):
    try:
        x = json.loads(line)
    except Exception:
        return None
    if not isinstance(x, dict):
        return None
    keys = sorted(x.keys())
    if x.get("action") == "hold":
        return {"action": "hold"} if keys == ["action"] else None
    if x.get("action") not in ("buy", "sell"):
        return None
    if keys != ["action", "pct"]:
        return None
    pct = x["pct"]
    if not isinstance(pct, int) or isinstance(pct, bool) or pct < 20 or pct > 100:
        return None
    return {"action": x["action"], "pct": pct}


class Engine:
    """Faithful port of LedgerEngine (sim/btc-ledger/ledger.ts)."""

    def __init__(self, steps):
        self.steps = steps
        self.btc = START
        self.qty = {a: 0 for a in UNIVERSE}
        self.latest = {}
        self.curve = [START]
        self.trades = 0
        self.pending = []  # dicts: asset, side, amount, step
        self.fees = 0

    def equity(self):
        e = self.btc
        for a, q in self.qty.items():
            if q > 0:
                e += value(q, self.latest[a])
        return e

    def run(self, decide):
        last = len(self.steps) - 1
        for k, step in enumerate(self.steps):
            self._fill(k, step)
            for cd in step:
                self.latest[cd["asset"]] = cd["c"]
                self._decide_one(k, cd, decide(k, cd), k == last)
            self.curve.append(self.equity())
        self.pending = []
        for a in UNIVERSE:
            q = self.qty[a]
            if q == 0:
                continue
            price = self.latest[a]
            gross = value(q, price)
            got = after_fee(gross)
            self.btc += got
            self.fees += gross - got
            self.qty[a] = 0
        self.curve.append(self.btc)

    def _decide_one(self, k, cd, line, is_last):
        d = parse_decision(line)
        if d is None or d["action"] == "hold" or is_last:
            return
        want = (self.equity() * d["pct"]) // 100
        if d["action"] == "buy":
            waiting = sum(p["amount"] for p in self.pending if p["side"] == "buy")
            if want > self.btc - waiting:
                return
            self.pending.append({"asset": cd["asset"], "side": "buy", "amount": want, "step": k})
            return
        selling = sum(p["amount"] for p in self.pending if p["side"] == "sell" and p["asset"] == cd["asset"])
        left = self.qty[cd["asset"]] - selling
        if left <= 0:
            return
        q = (want * PBTC) // cd["c"]
        if q == 0:
            return
        self.pending.append({"asset": cd["asset"], "side": "sell", "amount": min(q, left), "step": k})

    def _fill(self, k, step):
        opens = {cd["asset"]: cd["o"] for cd in step}
        for p in self.pending:
            open_ = opens.get(p["asset"])
            if open_ is None:
                continue
            if p["side"] == "buy":
                q = (after_fee(p["amount"]) * PBTC) // open_
                if q == 0:
                    continue
                self.btc -= p["amount"]
                self.qty[p["asset"]] += q
                self.fees += p["amount"] - after_fee(p["amount"])
            else:
                gross = value(p["amount"], open_)
                got = after_fee(gross)
                self.btc += got
                self.qty[p["asset"]] -= p["amount"]
                self.fees += gross - got
            self.trades += 1
        self.pending = []


def score_of(curve, trades):
    peak = curve[0]
    num, den = 1, 1
    for e in curve:
        if e > peak:
            peak = e
        if e * den < num * peak:
            num, den = e, peak
    final = curve[-1]
    return {
        "final": final,
        "score": (final * num) // den,
        "drawdown_ppm": ((den - num) * 1_000_000) // den,
        "trades": trades,
    }


def run_strategy(steps, decide):
    eng = Engine(steps)
    eng.run(decide)
    return score_of(eng.curve, eng.trades), eng


# ---------------------------------------------------------------- strategies
# Each strategy is a factory returning decide(step, candle) -> JSON string.
# Strategies keep their own per-asset state; the engine owns balances.

def strat_hold():
    def decide(step, cd):
        return '{"action":"hold"}'
    return decide


def strat_momentum():
    """Port of baselines/momentum: buy 20% on an up candle when flat, sell 100% on a down candle when holding."""
    held = {}
    pending = {}

    def decide(step, cd):
        a = cd["asset"]
        if pending.get(a) is not None and cd["t"] == pending[a][1] + STEP_MS:
            held[a] = pending[a][0] == "buy"
        pending[a] = None
        if cd["c"] > cd["o"] and not held.get(a, False):
            pending[a] = ("buy", cd["t"])
            return '{"action":"buy","pct":20}'
        if cd["c"] < cd["o"] and held.get(a, False):
            pending[a] = ("sell", cd["t"])
            return '{"action":"sell","pct":100}'
        return '{"action":"hold"}'
    return decide


def strat_buyhold(pcts=(34, 33, 33)):
    """Buy each asset once at step 0 with the given pcts of E, then never sell."""
    done = False

    def decide(step, cd):
        nonlocal done
        if step == 0 and not done:
            i = UNIVERSE.index(cd["asset"])
            if i == len(UNIVERSE) - 1:
                done = True
            return '{"action":"buy","pct":%d}' % pcts[i]
        return '{"action":"hold"}'
    return decide


class EmaState:
    def __init__(self):
        self.closes = []
        self.fast = None
        self.slow = None
        self.atr = None
        self.prev_close = None
        self.peak = 0.0      # peak log-price since entry
        self.entry = 0.0     # log-price at entry
        self.holding = False
        self.pending = None  # (side, t)
        self.cooldown_until = -1


def strat_trend(fast=8, slow=32, atr_n=14, target=35, stop_atr=3.0,
                stop_pct=0.025, guard=0.02, confirm=1, max_assets=3,
                exit_fast_below=True, no_buy_after=275):
    """EMA trend-following with ATR trailing stop and a global drawdown guard.

    The bot mirrors its own ledger (positions + BTC balance + pending fills)
    so it can size buys to a target share of total holdings E and knows when a
    pending order filled.  All money math here is float (sizing only); the
    engine stays exact.
    """
    st = {a: EmaState() for a in UNIVERSE}
    btc = float(START)
    qty = {a: 0.0 for a in UNIVERSE}      # units (float, sizing only)
    latest = {}
    pending = []  # (asset, side, amount_pbtc_or_qty, step)
    peak_e = float(START)

    def equity_now():
        e = btc
        for a in UNIVERSE:
            if qty[a] > 0 and a in latest:
                e += qty[a] * latest[a]
        return e

    def decide(step, cd):
        nonlocal btc, peak_e, pending
        a = cd["asset"]
        t = cd["t"]
        s = st[a]
        o, c = cd["o"] / PBTC, cd["c"] / PBTC
        # --- settle fills for this asset: pending orders fill at this candle's open
        new_pending = []
        for (pa, side, amt, pstep) in pending:
            if pa == a:
                if side == "buy":
                    q = (amt * 0.997) / o
                    btc -= amt
                    qty[a] += q
                    s.holding = True
                    s.entry = math.log(o)
                    s.peak = math.log(o)
                else:
                    gross = amt * o
                    btc += gross * 0.997
                    qty[a] -= amt
                    if qty[a] <= 1e-12:
                        qty[a] = 0.0
                        s.holding = False
            else:
                new_pending.append((pa, side, amt, pstep))
        pending = new_pending
        latest[a] = c

        # --- indicators on closes
        lc = math.log(c)
        s.closes.append(lc)
        if s.fast is None:
            s.fast = lc
            s.slow = lc
            s.atr = abs(math.log(cd["h"] / PBTC) - math.log(cd["l"] / PBTC)) or 0.002
            s.prev_close = lc
            return '{"action":"hold"}'
        af = 2.0 / (fast + 1)
        asl = 2.0 / (slow + 1)
        prev_fast, prev_slow = s.fast, s.slow
        s.fast = lc * af + s.fast * (1 - af)
        s.slow = lc * asl + s.slow * (1 - asl)
        tr = max(math.log(cd["h"] / PBTC) - math.log(cd["l"] / PBTC),
                 abs(math.log(cd["h"] / PBTC) - s.prev_close),
                 abs(math.log(cd["l"] / PBTC) - s.prev_close))
        s.atr = tr * (1.0 / atr_n) + s.atr * (1 - 1.0 / atr_n)
        s.prev_close = lc
        if s.holding and lc > s.peak:
            s.peak = lc

        e = equity_now()
        if e > peak_e:
            peak_e = e
        # --- global drawdown guard: liquidate everything, cool off
        if guard and e < peak_e * (1 - guard):
            if s.holding and not any(p[0] == a and p[1] == "sell" for p in pending):
                want = e  # sell 100% of E worth -> whole position
                q = want / c
                q = min(q, qty[a])
                if q > 0:
                    pending.append((a, "sell", q, step))
                    return '{"action":"sell","pct":100}'
            return '{"action":"hold"}'

        n_held = sum(1 for x in UNIVERSE if st[x].holding)
        trend_up = s.fast > s.slow and lc > s.fast
        trend_down = s.fast < s.slow or (exit_fast_below and lc < s.fast)
        # confirmation: require the fast/slow cross to persist `confirm` closes
        # (approximated by requiring the gap to be non-trivial)
        gap = (s.fast - s.slow)
        if s.holding:
            stop_hit = (s.peak - lc) > max(stop_pct, stop_atr * s.atr)
            if trend_down or stop_hit:
                q = qty[a]
                if q > 0 and not any(p[0] == a and p[1] == "sell" for p in pending):
                    pending.append((a, "sell", q, step))
                    return '{"action":"sell","pct":100}'
            return '{"action":"hold"}'
        # flat: consider entry
        if step > no_buy_after:
            return '{"action":"hold"}'
        if trend_up and gap > 0 and n_held < max_assets:
            cur_frac = (qty[a] * c) / e if e > 0 else 0.0
            need = target / 100.0 - cur_frac
            if need <= 0:
                return '{"action":"hold"}'
            pct = int(round(need * 100))
            pct = max(20, min(100, pct))
            spend = e * pct / 100.0
            waiting_buys = sum(p[2] for p in pending if p[1] == "buy")
            if spend > btc - waiting_buys:
                spend = btc - waiting_buys
                pct = int(spend / e * 100)
                if pct < 20:
                    return '{"action":"hold"}'
            pending.append((a, "buy", spend, step))
            return '{"action":"buy","pct":%d}' % pct
        return '{"action":"hold"}'
    return decide


STRATEGIES = {
    "hold": lambda p: strat_hold(),
    "momentum": lambda p: strat_momentum(),
    "buyhold": lambda p: strat_buyhold(tuple(int(x) for x in p.get("pcts", "34,33,33").split(","))),
    # The shipped strategy (same parameters as main.ts). experiments.py holds
    # the tuning history; this import is lazy to avoid a circular import.
    "final": lambda p: __import__("experiments").make_mom(
        n=72, entry=0.02, target=35, stop_pct=0.05,
        guard=0.02, cooldown=12, no_buy_after=275),
    "trend": lambda p: strat_trend(
        fast=int(p.get("fast", 8)), slow=int(p.get("slow", 32)),
        atr_n=int(p.get("atr_n", 14)), target=int(p.get("target", 35)),
        stop_atr=float(p.get("stop_atr", 3.0)), stop_pct=float(p.get("stop_pct", 0.025)),
        guard=float(p.get("guard", 0.02)), confirm=int(p.get("confirm", 1)),
        max_assets=int(p.get("max_assets", 3)),
        exit_fast_below=p.get("exit_fast_below", "1") == "1",
        no_buy_after=int(p.get("no_buy_after", 275))),
}


def fmt(m):
    return (f"final={m['final']/PBTC:.6f} BTC  score={m['score']/PBTC:.6f} BTC  "
            f"DD={m['drawdown_ppm']/10000:.3f}%  trades={m['trades']}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default=None)
    ap.add_argument("--strategy", default="final")
    ap.add_argument("--params", nargs="*", default=[])
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--walkforward", action="store_true",
                    help="run on first/second half of the window separately")
    args = ap.parse_args()
    if args.list:
        print(" ".join(sorted(STRATEGIES)))
        return
    kit = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ds = args.dataset or os.path.join(kit, "u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4-kit", "dataset")
    steps = load_quoted(ds)
    params = dict(kv.split("=", 1) for kv in args.params)
    if args.walkforward:
        for name, part in (("first-half", steps[:144]), ("second-half", steps[144:])):
            m, _ = run_strategy(part, STRATEGIES[args.strategy](params))
            print(f"{args.strategy} {name}: {fmt(m)}")
        return
    m, eng = run_strategy(steps, STRATEGIES[args.strategy](params))
    print(f"{args.strategy} {params}: {fmt(m)}  fees={eng.fees/PBTC:.6f} BTC")


if __name__ == "__main__":
    main()

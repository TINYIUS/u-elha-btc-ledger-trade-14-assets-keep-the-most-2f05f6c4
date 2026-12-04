#!/usr/bin/env python3
"""Strategy experiments on the practice window.

Shared Mirror ledger (float sizing mirror of the exact integer engine) plus
several signal families. Run: python3 experiments.py
"""
import math
import backtest as bt

PBTC = bt.PBTC
UNIVERSE = bt.UNIVERSE


class Mirror:
    """Float mirror of the bot's own ledger: btc balance, quantities, pending
    fills (settled lazily when the asset's next line arrives, at its open),
    equity and peak. Sizing only; the engine stays exact."""

    def __init__(self):
        self.btc = float(bt.START)
        self.qty = {a: 0.0 for a in UNIVERSE}
        self.latest = {}
        self.pending = []  # (asset, side, amount) amount: spend pBTC (buy) / qty units (sell)
        self.peak = float(bt.START)
        self.step = 0

    def settle(self, cd):
        a = cd["asset"]
        o = cd["o"] / PBTC
        keep = []
        for (pa, side, amt) in self.pending:
            if pa != a:
                keep.append((pa, side, amt))
                continue
            if side == "buy":
                q = (amt * 0.997) / o
                self.btc -= amt
                self.qty[a] += q
            else:
                self.btc += amt * o * 0.997
                self.qty[a] -= amt
                if self.qty[a] < 1e-9:
                    self.qty[a] = 0.0
        self.pending = keep
        self.latest[a] = cd["c"] / PBTC

    def equity(self):
        e = self.btc
        for a in UNIVERSE:
            if self.qty[a] > 0:
                e += self.qty[a] * self.latest.get(a, 0.0)
        return e

    def pos_frac(self, a):
        e = self.equity()
        return (self.qty[a] * self.latest.get(a, 0.0) / e) if e > 0 else 0.0

    def waiting_buys(self):
        return sum(amt for (_, side, amt) in self.pending if side == "buy")

    def has_pending(self, a, side=None):
        return any(pa == a and (side is None or s == side) for (pa, s, _) in self.pending)

    def buy(self, a, pct):
        """Issue a buy of pct% of E (clamped to what the BTC balance allows)."""
        e = self.equity()
        pct = max(20, min(100, pct))
        spend = e * pct / 100.0
        avail = self.btc - self.waiting_buys()
        if spend > avail:
            spend = avail
            pct = int(spend / e * 100)
            if pct < 20:
                return '{"action":"hold"}'
        self.pending.append((a, "buy", spend))
        return '{"action":"buy","pct":%d}' % pct

    def sell_all(self, a):
        if self.qty[a] <= 0 or self.has_pending(a, "sell"):
            return '{"action":"hold"}'
        self.pending.append((a, "sell", self.qty[a]))
        return '{"action":"sell","pct":100}'


def make_ema(fast=12, slow=48, target=40, gap_thr=0.0015, stop_pct=0.03,
             guard=0.02, cooldown=12, warmup=None, max_assets=3, no_buy_after=275):
    """EMA cross with hysteresis gap thresholds, trailing stop, drawdown guard
    that resets its peak after liquidating (so re-entry is possible)."""
    if warmup is None:
        warmup = slow
    m = Mirror()
    st = {}
    for a in UNIVERSE:
        st[a] = {"closes": [], "fast": None, "slow": None, "peak": 0.0,
                 "holding": False, "cool": -1}

    def decide(step, cd):
        a = cd["asset"]
        s = st[a]
        m.step = step
        m.settle(cd)
        lc = math.log(cd["c"] / PBTC)
        s["closes"].append(lc)
        if s["fast"] is None:
            s["fast"] = s["slow"] = lc
        else:
            af, asl = 2.0 / (fast + 1), 2.0 / (slow + 1)
            s["fast"] = lc * af + s["fast"] * (1 - af)
            s["slow"] = lc * asl + s["slow"] * (1 - asl)
        if s["holding"] and lc > s["peak"]:
            s["peak"] = lc
        e = m.equity()
        if e > m.peak:
            m.peak = e
        # guard: liquidate, reset peak, cool off
        if guard and e < m.peak * (1 - guard):
            m.peak = e
            for x in UNIVERSE:
                st[x]["cool"] = step + cooldown
            if s["holding"]:
                return m.sell_all(a)
            return '{"action":"hold"}'
        if s["holding"]:
            gap = s["fast"] - s["slow"]
            if gap < -gap_thr or (s["peak"] - lc) > stop_pct:
                s["holding"] = False
                return m.sell_all(a)
            return '{"action":"hold"}'
        if step < warmup or step > no_buy_after or step < s["cool"]:
            return '{"action":"hold"}'
        n_held = sum(1 for x in UNIVERSE if st[x]["holding"])
        if n_held >= max_assets:
            return '{"action":"hold"}'
        gap = s["fast"] - s["slow"]
        if gap > gap_thr and lc > s["fast"]:
            need = target / 100.0 - m.pos_frac(a)
            if need <= 0:
                return '{"action":"hold"}'
            pct = int(round(need * 100))
            d = m.buy(a, pct)
            if '"buy"' in d:
                s["holding"] = True
                s["peak"] = lc
            return d
        return '{"action":"hold"}'
    return decide


def make_mom(n=48, m=12, entry=0.015, exit_=-0.01, target=40, stop_pct=0.03,
             guard=0.02, cooldown=12, max_assets=3, no_buy_after=275):
    """N-candle momentum: buy when the N-step log return beats +entry and the
    M-step return is positive; sell when the N-step return falls below exit_
    or the trailing stop hits; drawdown guard with peak reset."""
    mir = Mirror()
    st = {}
    for a in UNIVERSE:
        st[a] = {"closes": [], "peak": 0.0, "holding": False, "cool": -1}

    def decide(step, cd):
        a = cd["asset"]
        s = st[a]
        mir.step = step
        mir.settle(cd)
        lc = math.log(cd["c"] / PBTC)
        s["closes"].append(lc)
        if s["holding"] and lc > s["peak"]:
            s["peak"] = lc
        e = mir.equity()
        if e > mir.peak:
            mir.peak = e
        if guard and e < mir.peak * (1 - guard):
            mir.peak = e
            for x in UNIVERSE:
                st[x]["cool"] = step + cooldown
            if s["holding"]:
                return mir.sell_all(a)
            return '{"action":"hold"}'
        if s["holding"]:
            rn = lc - s["closes"][-n - 1] if len(s["closes"]) > n else 0.0
            if rn < exit_ or (s["peak"] - lc) > stop_pct:
                s["holding"] = False
                return mir.sell_all(a)
            return '{"action":"hold"}'
        if step > no_buy_after or step < s["cool"] or len(s["closes"]) <= n:
            return '{"action":"hold"}'
        n_held = sum(1 for x in UNIVERSE if st[x]["holding"])
        if n_held >= max_assets:
            return '{"action":"hold"}'
        rn = lc - s["closes"][-n - 1]
        rm = lc - s["closes"][-m - 1] if len(s["closes"]) > m else 0.0
        if rn > entry and rm > 0:
            need = target / 100.0 - mir.pos_frac(a)
            if need <= 0:
                return '{"action":"hold"}'
            d = mir.buy(a, int(round(need * 100)))
            if '"buy"' in d:
                s["holding"] = True
                s["peak"] = lc
            return d
        return '{"action":"hold"}'
    return decide


def make_starter(target=40, stop_pct=0.03, guard=0.02, cooldown=12,
                 starter=20, mom_n=48, mom_entry=0.015, max_assets=3,
                 no_buy_after=275):
    """Buy a 20% starter in each asset at step 0, then scale to `target` when
    N-step momentum confirms; exits on momentum break / trailing stop / guard.
    The starter captures a rally that starts immediately; the stop+guard cap
    the cost when the window opens down."""
    mir = Mirror()
    st = {}
    for a in UNIVERSE:
        st[a] = {"closes": [], "peak": 0.0, "holding": False, "cool": -1,
                 "starter_done": False}

    def decide(step, cd):
        a = cd["asset"]
        s = st[a]
        mir.step = step
        mir.settle(cd)
        lc = math.log(cd["c"] / PBTC)
        s["closes"].append(lc)
        if s["holding"] and lc > s["peak"]:
            s["peak"] = lc
        e = mir.equity()
        if e > mir.peak:
            mir.peak = e
        if guard and e < mir.peak * (1 - guard):
            mir.peak = e
            for x in UNIVERSE:
                st[x]["cool"] = step + cooldown
            if s["holding"]:
                return mir.sell_all(a)
            return '{"action":"hold"}'
        if step == 0 and not s["starter_done"]:
            s["starter_done"] = True
            d = mir.buy(a, starter)
            if '"buy"' in d:
                s["holding"] = True
                s["peak"] = lc
            return d
        if s["holding"]:
            rn = lc - s["closes"][-mom_n - 1] if len(s["closes"]) > mom_n else 0.0
            if rn < -0.01 or (s["peak"] - lc) > stop_pct:
                s["holding"] = False
                return mir.sell_all(a)
            # scale up on confirmation
            if len(s["closes"]) > mom_n and rn > mom_entry and step <= no_buy_after:
                need = target / 100.0 - mir.pos_frac(a)
                if need * 100 >= 20:
                    return mir.buy(a, int(round(need * 100)))
            return '{"action":"hold"}'
        if step > no_buy_after or step < s["cool"] or len(s["closes"]) <= mom_n:
            return '{"action":"hold"}'
        n_held = sum(1 for x in UNIVERSE if st[x]["holding"])
        if n_held >= max_assets:
            return '{"action":"hold"}'
        rn = lc - s["closes"][-mom_n - 1]
        if rn > mom_entry:
            need = target / 100.0 - mir.pos_frac(a)
            if need <= 0:
                return '{"action":"hold"}'
            d = mir.buy(a, int(round(need * 100)))
            if '"buy"' in d:
                s["holding"] = True
                s["peak"] = lc
            return d
        return '{"action":"hold"}'
    return decide


def make_buyhold_guard(guard=0.02, cooldown=12, mom_n=48, mom_entry=0.015,
                       pcts=(34, 33, 33)):
    """Buy-and-hold with a drawdown guard (peak reset) and momentum re-entry."""
    mir = Mirror()
    st = {a: {"closes": [], "peak": 0.0, "holding": False, "cool": -1} for a in UNIVERSE}
    done = [False]

    def decide(step, cd):
        a = cd["asset"]
        s = st[a]
        mir.step = step
        mir.settle(cd)
        lc = math.log(cd["c"] / PBTC)
        s["closes"].append(lc)
        if s["holding"] and lc > s["peak"]:
            s["peak"] = lc
        e = mir.equity()
        if e > mir.peak:
            mir.peak = e
        if guard and e < mir.peak * (1 - guard):
            mir.peak = e
            for x in UNIVERSE:
                st[x]["cool"] = step + cooldown
            if s["holding"]:
                s["holding"] = False
                return mir.sell_all(a)
            return '{"action":"hold"}'
        if step == 0 and not done[0]:
            i = UNIVERSE.index(a)
            if i == len(UNIVERSE) - 1:
                done[0] = True
            d = mir.buy(a, pcts[i])
            if '"buy"' in d:
                s["holding"] = True
                s["peak"] = lc
            return d
        if s["holding"]:
            return '{"action":"hold"}'
        if step < s["cool"] or len(s["closes"]) <= mom_n:
            return '{"action":"hold"}'
        rn = lc - s["closes"][-mom_n - 1]
        if rn > mom_entry:
            i = UNIVERSE.index(a)
            d = mir.buy(a, pcts[i])
            if '"buy"' in d:
                s["holding"] = True
                s["peak"] = lc
            return d
        return '{"action":"hold"}'
    return decide


if __name__ == "__main__":
    steps = bt.load_quoted("../u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4-kit/dataset")

    def ev(name, decide):
        m, _ = bt.run_strategy(steps, decide)
        print(f"{name:52s} {bt.fmt(m)}")
        return m

    print("--- references ---")
    ev("hold", bt.strat_hold())
    ev("momentum baseline", bt.strat_momentum())
    ev("buyhold 34/33/33", bt.strat_buyhold())
    print("--- EMA with hysteresis + guard reset ---")
    for fast, slow in [(12, 48), (8, 32), (24, 72)]:
        for thr in (0.0015, 0.003):
            for target in (40, 50):
                ev(f"ema f={fast} s={slow} thr={thr} tgt={target}",
                   make_ema(fast=fast, slow=slow, target=target, gap_thr=thr))
    print("--- N-step momentum ---")
    for n, entry in [(48, 0.015), (48, 0.01), (24, 0.01), (72, 0.02), (96, 0.02)]:
        for target in (40, 50):
            ev(f"mom n={n} entry={entry} tgt={target}",
               make_mom(n=n, entry=entry, target=target))
    print("--- starter + scale-up ---")
    for target in (40, 50):
        ev(f"starter tgt={target}", make_starter(target=target))
    print("--- buyhold + guard ---")
    for g in (0.02, 0.03):
        ev(f"buyhold+guard g={g}", make_buyhold_guard(guard=g))

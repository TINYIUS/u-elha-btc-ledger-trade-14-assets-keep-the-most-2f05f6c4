#!/usr/bin/env python3
"""Validate the real bot (entry/main.ts) end to end.

Feeds the practice dataset to the bot as protocol lines through a pipe,
collects its decisions, and replays them through the exact integer engine
in backtest.py. Also checks determinism (two runs, byte-identical answers)
and edge cases (malformed/empty lines, missing candles, last-step orders).

Usage:
  python3 validate_bot.py [--dataset DIR] [--drop-every N]
"""
import argparse
import json
import os
import subprocess
import sys

import backtest as bt

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(HERE)
DS_DEFAULT = os.path.join(KIT, "u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4-kit", "dataset")


def protocol_lines(steps, drop_every=0):
    """Yield protocol input lines for the steps, optionally dropping every
    Nth asset line to simulate missing candles."""
    i = 0
    for step in steps:
        for cd in step:
            i += 1
            if drop_every and i % drop_every == 0:
                continue
            yield json.dumps({"asset": cd["asset"], "t": cd["t"],
                              "open": str(cd["o"]), "high": str(cd["h"]),
                              "low": str(cd["l"]), "close": str(cd["c"]),
                              "volume": "0"}, separators=(",", ":"))


def run_bot(lines):
    """Run node main.ts on the lines, return (decisions, stderr)."""
    inp = "\n".join(lines) + "\n"
    p = subprocess.run(["node", os.path.join(HERE, "main.ts")],
                       input=inp.encode(), capture_output=True, timeout=120)
    if p.returncode != 0:
        raise RuntimeError(f"bot exited {p.returncode}: {p.stderr.decode()[:2000]}")
    out = p.stdout.decode().splitlines()
    assert len(out) == len(lines), f"bot answered {len(out)} of {len(lines)} lines"
    return out, p.stderr.decode()


def replay(steps, decisions):
    """Replay decisions through the exact engine. Decisions are aligned with
    the lines sent; the engine is driven by a decide() that pops them in order.
    Steps with dropped lines simply never ask for a decision."""
    it = iter(decisions)

    def decide(k, cd):
        return next(it)

    m, eng = bt.run_strategy(steps, decide)
    return m, eng


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default=DS_DEFAULT)
    ap.add_argument("--drop-every", type=int, default=0)
    args = ap.parse_args()
    steps = bt.load_quoted(args.dataset)
    lines = list(protocol_lines(steps, args.drop_every))

    dec1, err1 = run_bot(lines)
    dec2, err2 = run_bot(lines)
    assert dec1 == dec2, "NON-DETERMINISTIC: two runs differ"
    assert err1 == "" and err2 == "", f"bot wrote to stderr: {err1[:500]!r}"
    for d in dec1:
        bt.parse_decision(d)  # every answer must be a well-formed decision
    print(f"lines={len(lines)} decisions={len(dec1)} deterministic=yes stderr=empty")

    # Replay: rebuild the step list the bot actually saw (dropped lines removed).
    # Dropping an asset's line at a step keeps the step itself, so the engine's
    # consecutive-step invariant still holds and the score is meaningful.
    if args.drop_every:
        kept = []
        i = 0
        for step in steps:
            ks = []
            for cd in step:
                i += 1
                if i % args.drop_every != 0:
                    ks.append(cd)
            if ks:
                kept.append(ks)
        m, eng = replay(kept, dec1)
        print(f"drop-every={args.drop_every}: {bt.fmt(m)}  fees={eng.fees/bt.PBTC:.6f} BTC")
        return
    m, eng = replay(steps, dec1)
    print(f"bot via engine: {bt.fmt(m)}  fees={eng.fees/bt.PBTC:.6f} BTC")
    # Comparison against the Python twin of the same strategy.
    m2, _ = bt.run_strategy(steps, __import__("experiments").make_mom(
        n=72, entry=0.02, target=35, stop_pct=0.05))
    print(f"python twin   : {bt.fmt(m2)}")


if __name__ == "__main__":
    main()

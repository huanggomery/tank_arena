#!/usr/bin/env python3
"""Engagement statistics from bot traces (GLM54_TRACE).

Usage: uv run python dev/engstats.py <trace-dir-or-file> [--span T] [--verbose]
Per round: combat frames, barrel-on-enemy share, shots, fire-decision reasons.
"""
import glob
import json
import math
import sys
from collections import Counter


def files_of(path):
    if glob.glob(path + "/*.jsonl"):
        return sorted(glob.glob(path + "/*.jsonl"))
    return [path]


def ang(a):
    return (a + math.pi) % (2 * math.pi) - math.pi


def main():
    a = sys.argv[1:]
    path = a[0]
    span = float(a[a.index("--span") + 1]) if "--span" in a else 0.0
    verbose = "--verbose" in a
    tot = Counter()
    rows_out = []
    for f in files_of(path):
        rows = [json.loads(l) for l in open(f)]
        c = Counter()
        for r in rows:
            if "fd" not in r:
                continue
            c["frames"] += 1
            if not r.get("combat"):
                continue
            c["combat"] += 1
            me = r["me"]
            e = min(r["enemies"], key=lambda e: (e[0] - me[0]) ** 2 + (e[1] - me[1]) ** 2) if r["enemies"] else None
            if e is None:
                continue
            if r["nthr"]:
                c["thr"] += 1
            off = abs(ang(math.atan2(e[1] - me[1], e[0] - me[0]) - me[2]))
            if off < math.radians(10):
                c["on10"] += 1
            if off < math.radians(25):
                c["on25"] += 1
            if abs(me[3]) < 12:
                c["still"] += 1
            if span and r["t"] > rows[-1]["t"] - span:
                c["last"] += 1
                if off < math.radians(10):
                    c["last_on10"] += 1
            if r["act"][2]:
                c["fired"] += 1
                continue
            if me[4] <= 0:
                c["noammo"] += 1
                continue
            if me[5] > 0:
                c["cd"] += 1
                continue
            fd = r["fd"]
            if not fd:
                c["fd_empty"] += 1
                continue
            for x in fd:
                if x[1] == "nolos":
                    c["nolos"] += 1
                elif x[1] == "lowq":
                    c["lowq"] += 1
                elif x[3] <= 0:
                    c["q<=0"] += 1
                elif not x[4]:
                    c["unsafe"] += 1
                else:
                    c["ready"] += 1
        tot.update(c)
        rows_out.append((f.split("/")[-1][:22], rows[-1]["t"], c))
        if verbose:
            print(f"{f.split('/')[-1][:22]} t_end={rows[-1]['t']:6.1f} {dict(c)}")
    comb = max(1, tot["combat"])
    print(f"TOTAL rounds={len(rows_out)} combat_frames={tot['combat']} ({tot['combat'] / 60 / max(1, len(rows_out)):.1f}s/round)")
    print(f"  barrel on enemy (<10deg) {100 * tot['on10'] / comb:.1f}%  (<25deg) {100 * tot['on25'] / comb:.1f}%  "
          f"still {100 * tot['still'] / comb:.1f}%  threats {100 * tot['thr'] / comb:.1f}%")
    print(f"  shots={tot['fired']} ({tot['fired'] / max(1, tot['combat']) * 60:.2f}/combat-s, {tot['fired'] / max(1, len(rows_out)):.2f}/round) "
          f"reasons: q<=0 {100 * tot['q<=0'] / comb:.0f}% lowq {100 * tot['lowq'] / comb:.0f}% nolos {100 * tot['nolos'] / comb:.0f}% "
          f"cd {100 * tot['cd'] / comb:.0f}% noammo {100 * tot['noammo'] / comb:.0f}% ready {tot['ready']}")
    if tot["last"]:
        print(f"  last {span:.0f}s before end: frames={tot['last']} on10={100 * tot['last_on10'] / max(1, tot['last']):.1f}%")


if __name__ == "__main__":
    main()

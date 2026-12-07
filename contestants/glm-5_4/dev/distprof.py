#!/usr/bin/env python3
"""Distance profile of duels: time spent per distance band, where kills / deaths happen.

Usage: uv run python dev/distprof.py <trace-dir>
"""
import glob
import json
import math
import sys
from collections import Counter

BANDS = [(0, 100), (100, 150), (150, 220), (220, 300), (300, 450), (450, 700), (700, 10 ** 9)]


def band(d):
    for lo, hi in BANDS:
        if lo <= d < hi:
            return f"{lo}-{hi if hi < 10 ** 9 else 'inf'}"


def main():
    time_in = Counter()
    mode_in = Counter()
    death_d = []
    kill_d = []
    shots = Counter()
    still_close = 0
    for f in sorted(glob.glob(sys.argv[1] + "/*.jsonl")):
        rows = []
        for line in open(f):
            if line.startswith("{"):
                try:
                    rows.append(json.loads(line))
                except Exception:
                    pass
        for i, r in enumerate(rows):
            me = r["me"]
            if not r["enemies"]:
                if i > 0 and rows[i - 1]["enemies"]:
                    prev = rows[i - 1]
                    e = prev["enemies"][0]
                    kill_d.append(math.hypot(e[0] - prev["me"][0], e[1] - prev["me"][1]))
                continue
            e = r["enemies"][0]
            d = math.hypot(e[0] - me[0], e[1] - me[1])
            time_in[band(d)] += 1
            if r.get("combat"):
                mode_in[band(d)] += 1
                if abs(me[3]) < 12.0 and d < 220.0:
                    still_close += 1
            if r["act"][2]:
                shots[band(d)] += 1
        last = rows[-1]
        if last["enemies"] and last["t"] < 115.0:
            e = last["enemies"][0]
            death_d.append(math.hypot(e[0] - last["me"][0], e[1] - last["me"][1]))
    tot = sum(time_in.values())
    print(f"frames with enemy alive: {tot} ({tot / 60:.0f}s)")
    for lo, hi in BANDS:
        b = band(lo + 1)
        print(f"  D {b:>9}: {100.0 * time_in[b] / max(1, tot):5.1f}% of time | in combat {100.0 * mode_in[b] / max(1, tot):5.1f}% | my shots {shots[b]}")
    print(f"my deaths: {len(death_d)} at D = {sorted(round(x) for x in death_d)}")
    print(f"my kills: {len(kill_d)} at D = {sorted(round(x) for x in kill_d)}")
    print(f"combat frames with |v|<12 at D<220: {still_close} ({100.0 * still_close / max(1, tot):.1f}% of time)")


if __name__ == "__main__":
    main()

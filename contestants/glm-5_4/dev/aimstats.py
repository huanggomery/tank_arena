#!/usr/bin/env python3
"""Enemy shots aimed at me: how they aim, and which of my motions dodge.

Usage: uv run python dev/aimstats.py <dir>
"""
import collections
import glob
import json
import math
import sys


def load(path):
    out = []
    for f in sorted(glob.glob(path + "/*.jsonl")):
        rows = []
        for line in open(f):
            if line.startswith("{"):
                try:
                    rows.append(json.loads(line))
                except Exception:
                    pass
        if rows:
            out.append(rows)
    return out


def main():
    rows_all = load(sys.argv[1])
    aim = collections.Counter()
    by_motion = collections.Counter()
    hit_by_motion = collections.Counter()
    my_shots = collections.Counter()
    for rows in rows_all:
        prev = set()
        t_end = rows[-1]["t"]
        for i, r in enumerate(rows):
            ids = set()
            me = r["me"]
            mx, my = me[0], me[1]
            v = me[3]
            vx, vy = math.cos(me[2]) * v, math.sin(me[2]) * v
            for b in r["bullets"]:
                ids.add((b[0], b[1], b[2], b[3]))
            for b in r["bullets"]:
                if (b[0], b[1], b[2], b[3]) in prev or b[4] > 0.03:
                    continue
                sp = math.hypot(b[2], b[3])
                if sp < 1e-6:
                    continue
                ux, uy = b[2] / sp, b[3] / sp
                rel = (mx - b[0]) * ux + (my - b[1]) * uy
                if rel <= 0.0 or rel > 700.0:
                    continue
                lat = abs((mx - b[0]) * uy - (my - b[1]) * ux)
                t = rel / sp
                px, py = mx + vx * t, my + vy * t
                lat_lead = abs((px - b[0]) * uy - (py - b[1]) * ux)
                mine = b[5] == -1
                vlat = vx * uy - vy * ux
                if abs(v) < 15:
                    motion = "stationary"
                elif abs(vlat) < 0.35 * abs(v):
                    motion = "radial"
                else:
                    motion = "lateral"
                if mine:
                    # my shot: did it end the trace (proxy for a kill) within flight time?
                    if t_end - r["t"] < t + 0.05 and t_end < 115.0:
                        my_shots[("kill", lat_lead < 14)] += 1
                    else:
                        my_shots[("no", lat_lead < 14)] += 1
                    continue
                if lat > 90.0:
                    continue
                aim[(lat < 14, lat_lead < 14)] += 1
                by_motion[motion] += 1
                # proxy for being hit: trace ends shortly after impact time
                if t_end - r["t"] < t + 0.06 and t_end < 115.0:
                    hit_by_motion[motion] += 1
            prev = ids
    print("enemy shots near my line (aimed_at_pos, aimed_at_lead):", dict(aim))
    print("enemy shots by my motion:", dict(by_motion))
    print("  of which I died within flight time:", dict(hit_by_motion))
    for m in by_motion:
        print(f"   {m}: {100.0 * hit_by_motion[m] / max(1, by_motion[m]):.1f}%")
    print("my shots (ended trace?, aimed within 14px):", dict(my_shots))


if __name__ == "__main__":
    main()

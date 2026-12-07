#!/usr/bin/env python3
"""Analyse the official replays of my matches (full per-tick frames).

Usage: uv run python dev/replay_analysis.py [match_id ...]   (default: all my matches)
"""
import glob
import gzip
import json
import math
import sys
from collections import Counter, defaultdict

REPLAYS = "/Users/bytedance/Project/tank_arena/replays"
ME = "glm-5_4"


def load(match_id):
    d = json.load(gzip.open(f"{REPLAYS}/{match_id}.frames.json.gz"))
    return d, [p["id"] for p in d["participants"]]


def shots_of(frames, k):
    """Ticks on which tank k spawned a bullet (muzzle proximity to a fresh bullet)."""
    out = []
    last = -99
    for i in range(1, len(frames)):
        b = frames[i][5]
        t0 = frames[i - 1][4][k]
        if not t0[3]:
            continue
        for bl in b:
            if bl[2] != k:
                continue
            if math.hypot(bl[0] - t0[0], bl[1] - t0[1]) < 32.0 and i - last > 3:
                out.append(i)
                last = i
                break
    return out


def main():
    ids = sys.argv[1:] or sorted(m.split("/")[-1].replace(".replay.json", "") for m in glob.glob(f"{REPLAYS}/match_*.replay.json"))
    tot = defaultdict(Counter)
    death_rows = []
    for mid in ids:
        d, names = load(mid)
        me = names.index(ME)
        for rnd in d["rounds"]:
            fr = rnd["frames"]
            alive_from = {k: next((i for i, f in enumerate(fr) if f[4][k][3]), None) for k in range(len(names))}
            alive_to = {}
            for k in range(len(names)):
                last = alive_from[k]
                for i, f in enumerate(fr):
                    if f[4][k][3]:
                        last = i
                alive_to[k] = last
            for k, n in enumerate(names):
                sh = shots_of(fr, k)
                tot[n]["shots"] += len(sh)
                tot[n]["alive_s"] += (alive_to[k] - alive_from[k] + 1) / 60.0 if alive_from[k] is not None else 0.0
                tot[n]["rounds"] += 1
            victim = me
            if alive_to[victim] >= len(fr) - 2:
                continue
            # who killed me: the bullet closest to me 2 ticks before death
            td = alive_to[victim]
            best = None
            for j in range(td - 4, td + 1):
                for bl in fr[j][5]:
                    dist = math.hypot(bl[0] - fr[j][4][victim][0], bl[1] - fr[j][4][victim][1])
                    if best is None or dist < best[0]:
                        best = (dist, bl[2], j)
            killer = names[best[1]] if best else "?"
            # distance to the killer and my motion during the 1.5 s before death
            kk = best[1] if best else None
            dists = []
            stopped = 0
            for j in range(max(0, td - 90), td + 1):
                if kk is not None and fr[j][4][kk][3]:
                    dists.append(math.hypot(fr[j][4][kk][0] - fr[j][4][victim][0], fr[j][4][kk][1] - fr[j][4][victim][1]))
            for j in range(max(1, td - 60), td):
                if math.hypot(fr[j][4][victim][0] - fr[j - 1][4][victim][0], fr[j][4][victim][1] - fr[j - 1][4][victim][1]) < 0.2:
                    stopped += 1
            near_b = sum(1 for bl in fr[td][5] if math.hypot(bl[0] - fr[td][4][victim][0], bl[1] - fr[td][4][victim][1]) < 200.0)
            my_shots = len(shots_of(fr, me))
            k_shots = len(shots_of(fr, kk)) if kk is not None else -1
            death_rows.append((mid[-6:], rnd["round"], fr[td][1], killer, dists[0] if dists else -1, dists[-1] if dists else -1,
                               stopped, len(fr[td][5]), near_b, my_shots, k_shots))
    print("=== per-bot totals over my matches ===")
    for n, c in tot.items():
        print(f"  {n:<16} rounds={c['rounds']:2d} shots={c['shots']:4d} ({c['shots'] / max(1, c['alive_s']):.2f}/s while alive) "
              f"alive_time={c['alive_s']:.0f}s")
    print("\n=== my deaths: match round t killer | D(killer) at -1.5s -> at death | stopped ticks of last 60 | bullets in flight (within 200px) | my shots / killer shots in round ===")
    for r in death_rows:
        print(f"  {r[0]} R{r[1]} t={r[2]:6.2f} by {r[3]:<16} D {r[4]:4.0f}->{r[5]:4.0f} stopped={r[6]:2d}/60 bullets={r[7]:2d}({r[8]:2d}) shots me/killer={r[9]}/{r[10]}")


if __name__ == "__main__":
    main()

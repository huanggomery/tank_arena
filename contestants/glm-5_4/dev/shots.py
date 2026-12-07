#!/usr/bin/env python3
"""Analyse my deaths from bot traces: how the killing bullet was fired and what I did.

Usage: uv run python dev/shots.py <dir>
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


def key(b):
    return (b[0], b[1], b[2], b[3])


def main():
    rows_all = load(sys.argv[1])
    stat = collections.Counter()
    lat_move = []
    lead_ok = collections.Counter()
    examples = []
    deaths = 0
    for rows in rows_all:
        t_end = rows[-1]["t"]
        if t_end > 115.0:
            continue
        deaths += 1
        r = rows[-1]
        me = r["me"]
        if not r["bullets"]:
            stat["no_bullets"] += 1
            continue
        b = min(r["bullets"], key=lambda b: math.hypot(b[0] - me[0], b[1] - me[1]))
        d = math.hypot(b[0] - me[0], b[1] - me[1])
        if d > 60.0:
            stat["killed_without_nearby_bullet(laser/poison?)"] += 1
            continue
        own = b[5] == 1
        stat["own" if own else "enemy"] += 1
        sp = math.hypot(b[2], b[3])
        ux, uy = b[2] / sp, b[3] / sp
        # frame when the bullet was fired
        k = key(b)
        i0 = len(rows) - 1
        for i in range(len(rows) - 2, -1, -1):
            if not any(key(q) == k for q in rows[i]["bullets"]):
                break
        i0 = i + 1
        fr = rows[i0]
        i_fire = i0 - 1 if i0 > 0 else 0
        ff = rows[i_fire]
        m0 = ff["me"]
        mx, my = m0[0], m0[1]
        # distance from us to bullet path line at fire time
        rel = (mx - b[0]) * ux + (my - b[1]) * uy
        # lateral offset of my position at fire time from the line (line through bullet)
        lat0 = abs((mx - b[0]) * uy - (my - b[1]) * ux)
        v = m0[3]
        vx, vy = math.cos(m0[2]) * v, math.sin(m0[2]) * v
        vlat = vx * uy - vy * ux
        vlong = vx * ux + vy * uy
        dist = rel  # approx distance along the line
        t = max(0.0, rel) / sp
        # where would I be at impact time if moving straight
        px, py = mx + vx * t, my + vy * t
        lat_lead = abs((px - b[0]) * uy - (py - b[1]) * ux)
        dist_e = min((math.hypot(e[0] - mx, e[1] - my), j) for j, e in enumerate(ff["enemies"]))[0] if ff["enemies"] else -1
        age = b[4]
        bounces = age * sp > dist_e + 40 if dist_e > 0 else False
        stat["direct" if age * sp < dist_e + 60 else "bounced"] += 1
        stat["moving_laterally" if abs(vlat) > 60 else ("stationary" if abs(v) < 20 else "along_line")] += 1
        lead_ok[(lat0 < 14, lat_lead < 14)] += 1
        lat_move.append((round(dist_e), round(lat0), round(lat_lead), round(vlat), round(age, 2)))
        if len(examples) < 14:
            examples.append(lat_move[-1])
    print("deaths(early-ended traces):", deaths)
    print(dict(stat))
    print("(aimed at my pos, aimed at my lead) ->", dict(lead_ok))
    print("examples (D_enemy, lat_now, lat_lead, v_lat, bullet_age):", examples)


if __name__ == "__main__":
    main()

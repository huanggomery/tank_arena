#!/usr/bin/env python3
"""Deaths caused by bullets first seen at a given distance: how I moved during the flight.

Usage: uv run python dev/deaths.py <dir> [--lo 200] [--hi 320] [--n 3] [--every 3]
"""
import math
import sys

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from trk import load, track_back  # noqa: E402


def main():
    a = sys.argv[1:]
    lo, hi, limit, every = 0.0, 1e9, 3, 3
    i = 1
    while i < len(a):
        if a[i] == "--lo":
            lo = float(a[i + 1]); i += 2
        elif a[i] == "--hi":
            hi = float(a[i + 1]); i += 2
        elif a[i] == "--n":
            limit = int(a[i + 1]); i += 2
        elif a[i] == "--every":
            every = int(a[i + 1]); i += 2
        else:
            i += 1
    shown = 0
    for f, rows in load(a[0]):
        t_end = rows[-1]["t"]
        if t_end > 115.0:
            continue
        r = rows[-1]
        me = r["me"]
        if not r["bullets"]:
            continue
        b = min(r["bullets"], key=lambda b: math.hypot(b[0] - me[0], b[1] - me[1]))
        if b[5] < 0 or math.hypot(b[0] - me[0], b[1] - me[1]) > 45.0:
            continue
        i0 = track_back(rows, len(rows) - 1, b)
        r0 = rows[i0]
        m0 = r0["me"]
        sp = math.hypot(b[2], b[3])
        rel = (m0[0] - b[0]) * b[2] / sp + (m0[1] - b[1]) * b[3] / sp
        if not (lo <= rel < hi):
            continue
        shown += 1
        if shown > limit:
            break
        print(f"== {f.split('/')[-1]} died t={t_end:.2f}; bullet first seen t={r0['t']:.2f} at {rel:.0f} px, {len(rows) - i0} frames before death")
        for j in range(i0, len(rows), every):
            q = rows[j]
            m = q["me"]
            print(f"  t={q['t']:.2f} me=({m[0]:.0f},{m[1]:.0f}) a={m[2]:.2f} v={m[3]:.0f} act={q['act'][:2]} dance={q.get('dance')} nthr={q.get('nthr')} real={q.get('real')} D={q.get('D')} mode={q.get('mode')}")
    print(f"-- {shown} matching deaths")


if __name__ == "__main__":
    main()

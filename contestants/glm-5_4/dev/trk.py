"""Shared helpers for the dev/ analysis scripts (bullet tracking across frames)."""
import glob
import json
import math

DT = 1.0 / 60.0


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
            out.append((f, rows))
    return out


def track_back(rows, i, b):
    """Index of the first row in which bullet ``b`` (seen in row ``i``) was observed."""
    j = i
    x, y, vx, vy = b[0], b[1], b[2], b[3]
    while j > 0:
        px, py = x - vx * DT, y - vy * DT
        best = None
        for q in rows[j - 1]["bullets"]:
            if abs(q[2] - vx) > 0.6 or abs(q[3] - vy) > 0.6:
                continue
            d = math.hypot(q[0] - px, q[1] - py)
            if d < 12.0 and (best is None or d < best[0]):
                best = (d, q)
        if best is None:
            break
        x, y, vx, vy = best[1][0], best[1][1], best[1][2], best[1][3]
        j -= 1
    return j

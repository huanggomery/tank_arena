"""Validate shared.Maze against the reference physics in arena_physics.py."""
from __future__ import annotations

import glob
import json
import math
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import arena_physics as ap  # noqa: E402
from shared import Maze  # noqa: E402

WALLS_JSON = sorted(glob.glob(str(ROOT / "dev" / "probe_out" / "*.jsonl")))[0]


class W:
    __slots__ = ("x1", "y1", "x2", "y2", "wall_type")

    def __init__(self, d):
        self.x1 = d["x1"]
        self.y1 = d["y1"]
        self.x2 = d["x2"]
        self.y2 = d["y2"]
        self.wall_type = "solid"


def load_walls():
    for line in open(WALLS_JSON):
        r = json.loads(line)
        if r.get("kind") == "round_start":
            return [W(w) for w in r["map_info"]["walls"]]
    raise SystemExit("no walls")


def rnd_free(mz: Maze, rng: random.Random, margin=16.0):
    while True:
        x = rng.uniform(14, mz.w - 14)
        y = rng.uniform(14, mz.h - 14)
        if mz.clearance(x, y) >= margin:
            return x, y


def test_trace(n=300):
    walls = load_walls()
    mz = Maze(16, 11, 100.0)
    mz.update(walls)
    rng = random.Random(1)
    worst = 0.0
    bad = 0
    for _ in range(n):
        x, y = rnd_free(mz, rng)
        a = rng.uniform(0, math.tau)
        ux, uy = math.cos(a), math.sin(a)
        pts, cum = mz.trace(x, y, ux, uy, 2000.0, 6)
        # engine
        ex, ey, evx, evy, bl = x, y, ux * 340.0, uy * 340.0, 6
        times = [0.3, 0.9, 1.7, 2.9, 4.5]
        ti = 0
        alive = True
        for f in range(1, 361):
            res = ap.step_bullet_ccd(ex, ey, evx, evy, bl, walls, 1 / 60.0)
            ex, ey, evx, evy, bl = res.x, res.y, res.vx, res.vy, res.bounces_left
            if res.destroyed_by_bounce_limit:
                alive = False
                break
            t = f / 60.0
            while ti < len(times) and t >= times[ti] - 1e-9:
                s = 340.0 * times[ti]
                px, py = mz.point_at(pts, cum, s)
                d = math.hypot(px - ex, py - ey)
                worst = max(worst, d)
                if d > 0.01:
                    bad += 1
                    if bad <= 5:
                        print("MISMATCH trace", (x, y, a), "t", times[ti], "mine", (px, py), "eng", (ex, ey))
                ti += 1
        if alive and ti < len(times):
            # engine bullet still alive past 4.5 s? fine
            pass
    print(f"trace: n={n} worst={worst:.4f} bad={bad}")


def test_step(n=200):
    walls = load_walls()
    mz = Maze(16, 11, 100.0)
    mz.update(walls)
    rng = random.Random(2)
    worst = 0.0
    bad = 0
    for _ in range(n):
        x, y = rnd_free(mz, rng, margin=14.5)
        a = rng.uniform(0, math.tau)
        sp = 0.0
        ex, ey, ea, esp = x, y, a, 0.0
        mx, my, ma, msp = x, y, a, 0.0
        for f in range(90):
            if f % 20 == 0:
                mv = rng.choice([-1, 0, 1, 1, 1])
                tn = rng.choice([-1, 0, 1])
            ex, ey, ea, esp = ap.step_tank_kinematics_inertial(ex, ey, ea, esp, mv, tn, walls, 1600.0, 1100.0, 1 / 60.0)
            mx, my, ma, msp = mz.step(mx, my, ma, msp, mv, tn)
            d = math.hypot(mx - ex, my - ey)
            if d > worst:
                worst = d
                winfo = (f, (x, y, a), (mv, tn), (mx, my), (ex, ey), (ma, ea))
            if d > 0.5:
                bad += 1
                break
    print(f"step: n={n} worst={worst:.4f} bad={bad}")
    if bad:
        print("worst info", winfo)


if __name__ == "__main__":
    test_trace()
    test_step()

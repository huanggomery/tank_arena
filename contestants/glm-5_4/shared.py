from __future__ import annotations

"""Shared utilities for contestant 'glm-5_4' across Free-For-All and Deathmatch modes.

This file is owned by the contestant. Feel free to place shared strategy helpers here.

Only grid navigation and poly-line geometry live here.  Every physical query
(wall contact, line of sight, bullet and laser paths, tank kinematics) is made
through ``arena_physics``, the engine's own kernel, so the bots never reason
with an approximation of the rules they are judged by.
"""

import heapq
import math
from collections import deque


def wrap_angle(angle: float) -> float:
    """Wrap an angle in radians to [-pi, pi)."""
    return (angle + math.pi) % math.tau - math.pi


class Maze:
    """Grid maze built from the wall segments of ``obs.walls``.

    Walls lie on cell edges (unit length ``cell_size``).  They are stored in two
    sets: ``V[c, r]`` is the wall on the vertical line ``x = c*cs`` spanning row
    ``r`` (left edge of cell ``(c, r)``); ``H[c, r]`` is the wall on the
    horizontal line ``y = r*cs`` spanning column ``c`` (top edge of cell
    ``(c, r)``).  Walls that are not grid aligned are kept in ``extra`` and are
    tested with exact segment intersection.
    """

    __slots__ = (
        "cols", "rows", "cs", "w", "h", "V", "H", "extra", "nbr", "sig",
        "corners", "_bfs_cache",
    )

    def __init__(self, cols: int = 16, rows: int = 11, cs: float = 100.0) -> None:
        self.cols = cols
        self.rows = rows
        self.cs = cs
        self.w = cols * cs
        self.h = rows * cs
        self.V = set()
        self.H = set()
        self.extra = []
        self.nbr = {}
        self.sig = None
        self.corners = {}

    # ------------------------------------------------------------------ build
    def update(self, walls) -> bool:
        """Rebuild from ``obs.walls``; returns True when anything changed."""
        n = len(walls)
        if n:
            a = walls[0]
            b = walls[-1]
            sig = (n, a.x1, a.y1, a.x2, a.y2, b.x1, b.y1, b.x2, b.y2)
        else:
            sig = (0,)
        if sig == self.sig:
            return False
        self.sig = sig
        cs = self.cs
        V = set()
        H = set()
        extra = []
        for w in walls:
            x1 = w.x1
            y1 = w.y1
            x2 = w.x2
            y2 = w.y2
            if x1 == x2:
                c = round(x1 / cs)
                if abs(x1 - c * cs) < 1e-6:
                    r0 = y1 / cs
                    r1 = y2 / cs
                    if abs(r0 - round(r0)) < 1e-6 and abs(r1 - round(r1)) < 1e-6:
                        ra = int(round(r0))
                        rb = int(round(r1))
                        if ra > rb:
                            ra, rb = rb, ra
                        for r in range(ra, rb):
                            V.add((c, r))
                        continue
            elif y1 == y2:
                r = round(y1 / cs)
                if abs(y1 - r * cs) < 1e-6:
                    c0 = x1 / cs
                    c1 = x2 / cs
                    if abs(c0 - round(c0)) < 1e-6 and abs(c1 - round(c1)) < 1e-6:
                        ca = int(round(c0))
                        cb = int(round(c1))
                        if ca > cb:
                            ca, cb = cb, ca
                        for c in range(ca, cb):
                            H.add((c, r))
                        continue
            if abs(x1 - x2) > 1e-9 or abs(y1 - y2) > 1e-9:
                extra.append((x1, y1, x2, y2))
        self.V = V
        self.H = H
        self.extra = extra
        self._build_neighbors()
        self.corners = {}
        return True

    def _build_neighbors(self) -> None:
        V = self.V
        H = self.H
        cols = self.cols
        rows = self.rows
        nbr = {}
        for r in range(rows):
            for c in range(cols):
                out = []
                if c > 0 and (c, r) not in V:
                    out.append((c - 1, r))
                if c < cols - 1 and (c + 1, r) not in V:
                    out.append((c + 1, r))
                if r > 0 and (c, r) not in H:
                    out.append((c, r - 1))
                if r < rows - 1 and (c, r + 1) not in H:
                    out.append((c, r + 1))
                nbr[(c, r)] = tuple(out)
        self.nbr = nbr

    # -------------------------------------------------------------- geometry
    def cell_of(self, x: float, y: float) -> tuple[int, int]:
        c = int(x // self.cs)
        r = int(y // self.cs)
        if c < 0:
            c = 0
        elif c >= self.cols:
            c = self.cols - 1
        if r < 0:
            r = 0
        elif r >= self.rows:
            r = self.rows - 1
        return (c, r)

    def center(self, c: int, r: int) -> tuple[float, float]:
        cs = self.cs
        return ((c + 0.5) * cs, (r + 0.5) * cs)

    def point_at(self, pts, cum, s: float) -> tuple[float, float]:
        """Point at arc-length ``s`` on a poly-line (clamped)."""
        if s <= 0.0:
            return pts[0]
        if s >= cum[-1]:
            return pts[-1]
        # linear scan (few vertices)
        i = 1
        n = len(cum)
        while i < n and cum[i] < s:
            i += 1
        x1, y1 = pts[i - 1]
        x2, y2 = pts[i]
        c0 = cum[i - 1]
        c1 = cum[i]
        f = (s - c0) / (c1 - c0) if c1 > c0 else 0.0
        return (x1 + (x2 - x1) * f, y1 + (y2 - y1) * f)

    def seg_dist(self, pts, cum, px: float, py: float, s_lo: float, s_hi: float):
        """Minimum distance from point p to the poly-line between arc-lengths.

        Returns ``(dist, s)`` where ``s`` is the arc-length of the closest
        point (clamped to ``[s_lo, s_hi]``).
        """
        best = 1e18
        best_s = s_lo
        n = len(pts)
        for i in range(1, n):
            c1 = cum[i]
            if c1 < s_lo:
                continue
            c0 = cum[i - 1]
            if c0 > s_hi:
                break
            x1, y1 = pts[i - 1]
            x2, y2 = pts[i]
            dx = x2 - x1
            dy = y2 - y1
            L2 = dx * dx + dy * dy
            if L2 < 1e-12:
                continue
            t = ((px - x1) * dx + (py - y1) * dy) / L2
            # clamp to [s_lo, s_hi] window on this segment
            tlo = 0.0 if c0 >= s_lo else (s_lo - c0) / (c1 - c0)
            thi = 1.0 if c1 <= s_hi else (s_hi - c0) / (c1 - c0)
            if t < tlo:
                t = tlo
            elif t > thi:
                t = thi
            qx = x1 + dx * t
            qy = y1 + dy * t
            d = math.hypot(px - qx, py - qy)
            if d < best:
                best = d
                best_s = c0 + t * (c1 - c0)
        return best, best_s

    # ----------------------------------------------------------- wall distance
    def clearance(self, x: float, y: float) -> float:
        """Distance from a point to the nearest wall (exact for grid walls)."""
        cs = self.cs
        c = int(x // cs)
        r = int(y // cs)
        x0 = c * cs
        y0 = r * cs
        best = 1e9
        V = self.V
        H = self.H
        if (c, r) in V:
            best = min(best, x - x0)
        if (c + 1, r) in V:
            best = min(best, x0 + cs - x)
        if (c, r) in H:
            best = min(best, y - y0)
        if (c, r + 1) in H:
            best = min(best, y0 + cs - y)
        for (cx, cy, vk, hk) in (
            (x0, y0, (c, r - 1), (c - 1, r)),
            (x0 + cs, y0, (c + 1, r - 1), (c + 1, r)),
            (x0, y0 + cs, (c, r + 1), (c - 1, r + 1)),
            (x0 + cs, y0 + cs, (c + 1, r + 1), (c + 1, r + 1)),
        ):
            if vk in V or hk in H:
                d = math.hypot(x - cx, y - cy)
                if d < best:
                    best = d
        for (x1, y1, x2, y2) in self.extra:
            d = _point_seg_dist(x, y, x1, y1, x2, y2)
            if d < best:
                best = d
        return best

    def path_clear(self, x1: float, y1: float, x2: float, y2: float, R: float = 15.0) -> bool:
        """True when a circle of radius R may travel straight from A to B."""
        d = math.hypot(x2 - x1, y2 - y1)
        n = int(d / 8.0) + 1
        for i in range(n + 1):
            f = i / n
            if self.clearance(x1 + (x2 - x1) * f, y1 + (y2 - y1) * f) < R:
                return False
        return True

    # ------------------------------------------------------------- searching
    def dijkstra(self, start, cost: dict, goal_test=None):
        """Cheapest paths from ``start`` (a cell) over the 4-connected grid.

        ``cost[cell]`` is the extra cost of entering a cell.  Returns
        ``(dist, prev)`` dictionaries.
        """
        nbr = self.nbr
        INF = 1e18
        dist = {start: 0.0}
        prev = {start: None}
        heap = [(0.0, start)]
        push = heapq.heappush
        pop = heapq.heappop
        while heap:
            d, cur = pop(heap)
            if d > dist.get(cur, INF):
                continue
            if goal_test is not None and goal_test(cur):
                break
            for nb in nbr.get(cur, ()):
                nd = d + 1.0 + cost.get(nb, 0.0)
                if nd < dist.get(nb, INF):
                    dist[nb] = nd
                    prev[nb] = cur
                    push(heap, (nd, nb))
        return dist, prev

    def bfs(self, start) -> dict:
        nbr = self.nbr
        dist = {start: 0}
        dq = deque([start])
        while dq:
            cur = dq.popleft()
            d = dist[cur] + 1
            for nb in nbr.get(cur, ()):
                if nb not in dist:
                    dist[nb] = d
                    dq.append(nb)
        return dist

    @staticmethod
    def path_to(prev, target) -> list:
        out = [target]
        while prev.get(out[-1]) is not None:
            out.append(prev[out[-1]])
        out.reverse()
        return out


def _point_seg_dist(px, py, x1, y1, x2, y2):
    abx = x2 - x1
    aby = y2 - y1
    L2 = abx * abx + aby * aby
    if L2 < 1e-12:
        return math.hypot(px - x1, py - y1)
    s = ((px - x1) * abx + (py - y1) * aby) / L2
    if s < 0.0:
        s = 0.0
    elif s > 1.0:
        s = 1.0
    return math.hypot(px - (x1 + s * abx), py - (y1 + s * aby))

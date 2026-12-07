from __future__ import annotations

"""Shared utilities for contestant 'glm-5_4' across Free-For-All and Deathmatch modes.

This file is owned by the contestant. Feel free to place shared strategy helpers here.
"""

import heapq
import math
from collections import deque

TAU = math.tau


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

    def cast(self, x: float, y: float, ux: float, uy: float, max_len: float):
        """First wall hit along the ray (x, y) + t*(ux, uy), t <= max_len.

        ``ux, uy`` need not be normalised; ``max_len`` is then a parameter
        bound.  Returns ``(t, nx, ny)`` with the outward (anti-ray) normal, or
        ``None``.
        """
        V = self.V
        H = self.H
        cs = self.cs
        rows = self.rows
        cols = self.cols
        if ux > 1e-12:
            cx = int(x // cs) + 1
            tv = (cx * cs - x) / ux
            dtx = cs / ux
            scx = 1
        elif ux < -1e-12:
            cx = int(x // cs)
            tv = (cx * cs - x) / ux
            dtx = -cs / ux
            scx = -1
        else:
            cx = -5
            tv = 1e18
            dtx = 0.0
            scx = 0
        if uy > 1e-12:
            ry = int(y // cs) + 1
            th = (ry * cs - y) / uy
            dth = cs / uy
            scy = 1
        elif uy < -1e-12:
            ry = int(y // cs)
            th = (ry * cs - y) / uy
            dth = -cs / uy
            scy = -1
        else:
            ry = -5
            th = 1e18
            dth = 0.0
            scy = 0
        eps_t = 1e-7
        while True:
            t = tv if tv <= th else th
            if t >= max_len:
                break
            hv = False
            hh = False
            tv0 = tv
            th0 = th
            if tv <= th + eps_t:
                ya = y + uy * tv
                rr = int(ya // cs)
                if rr < 0:
                    rr = 0
                elif rr >= rows:
                    rr = rows - 1
                hv = (cx, rr) in V
                if not hv:
                    fr = ya - rr * cs
                    if fr < 1e-6 and rr > 0:
                        hv = (cx, rr - 1) in V
                    elif cs - fr < 1e-6 and rr < rows - 1:
                        hv = (cx, rr + 1) in V
                cx += scx
                tv += dtx
            if th0 <= tv0 + eps_t:
                xa = x + ux * th0
                cc = int(xa // cs)
                if cc < 0:
                    cc = 0
                elif cc >= cols:
                    cc = cols - 1
                hh = (cc, ry) in H
                if not hh:
                    fr = xa - cc * cs
                    if fr < 1e-6 and cc > 0:
                        hh = (cc - 1, ry) in H
                    elif cs - fr < 1e-6 and cc < cols - 1:
                        hh = (cc + 1, ry) in H
                ry += scy
                th += dth
            if hv or hh:
                nx = 0.0
                ny = 0.0
                if hv:
                    nx = -float(scx)
                if hh:
                    ny = -float(scy)
                return (t, nx, ny)
        if self.extra:
            best = None
            for (x1, y1, x2, y2) in self.extra:
                hit = _seg_ray(x, y, ux, uy, x1, y1, x2, y2)
                if hit is not None and hit[0] < max_len and (best is None or hit[0] < best[0]):
                    best = hit
            if best is not None:
                return best
        return None

    def trace(self, x: float, y: float, ux: float, uy: float, max_len: float, max_bounces: int):
        """Poly-line followed by a point projectile that mirrors on walls.

        Returns ``(points, lengths)`` where ``points[i]`` is a vertex and
        ``lengths[i]`` the cumulative length at ``points[i]``.
        """
        ux, uy = _norm(ux, uy)
        pts = [(x, y)]
        cum = [0.0]
        done = 0.0
        rem = max_len
        for _ in range(max_bounces + 1):
            hit = self.cast(x, y, ux, uy, rem)
            if hit is None:
                x += ux * rem
                y += uy * rem
                pts.append((x, y))
                cum.append(done + rem)
                return pts, cum
            t, nx, ny = hit
            x += ux * t
            y += uy * t
            done += t
            rem -= t
            pts.append((x, y))
            cum.append(done)
            if rem <= 1e-9:
                return pts, cum
            # mirror
            d = ux * nx + uy * ny
            if d < 0.0:
                ux -= 2.0 * d * nx
                uy -= 2.0 * d * ny
            x += nx * 1e-4
            y += ny * 1e-4
        return pts, cum

    def los(self, x1: float, y1: float, x2: float, y2: float) -> bool:
        dx = x2 - x1
        dy = y2 - y1
        d = math.hypot(dx, dy)
        if d < 1e-9:
            return True
        return self.cast(x1, y1, dx / d, dy / d, d - 1e-6) is None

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

    # ----------------------------------------------------------- tank motion
    def resolve(self, x: float, y: float, R: float = 14.0) -> tuple[float, float]:
        """Push a circle of radius R out of the grid walls (cell local, fast)."""
        cs = self.cs
        V = self.V
        H = self.H
        c = int(x // cs)
        r = int(y // cs)
        if (c, r) in V:
            lim = c * cs + R
            if x < lim:
                x = lim
        if (c + 1, r) in V:
            lim = (c + 1) * cs - R
            if x > lim:
                x = lim
        if (c, r) in H:
            lim = r * cs + R
            if y < lim:
                y = lim
        if (c, r + 1) in H:
            lim = (r + 1) * cs - R
            if y > lim:
                y = lim
        # corners (walls adjacent to the corner but outside this cell)
        x0 = c * cs
        y0 = r * cs
        x1 = x0 + cs
        y1 = y0 + cs
        if (y - y0 < R) or (y1 - y < R) or (x - x0 < R) or (x1 - x < R):
            R2 = R * R
            if ((c, r - 1) in V or (c - 1, r) in H) and x - x0 < R and y - y0 < R:
                x, y = _corner_push(x, y, x0, y0, R, 1.0, 1.0, R2)
            if ((c + 1, r - 1) in V or (c + 1, r) in H) and x1 - x < R and y - y0 < R:
                x, y = _corner_push(x, y, x1, y0, R, -1.0, 1.0, R2)
            if ((c, r + 1) in V or (c - 1, r + 1) in H) and x - x0 < R and y1 - y < R:
                x, y = _corner_push(x, y, x0, y1, R, 1.0, -1.0, R2)
            if ((c + 1, r + 1) in V or (c + 1, r + 1) in H) and x1 - x < R and y1 - y < R:
                x, y = _corner_push(x, y, x1, y1, R, -1.0, -1.0, R2)
        return x, y

    def step(self, x: float, y: float, angle: float, speed: float, move: int, turn: int,
             dt: float = 1.0 / 60.0, turn_speed: float = 3.4, fwd: float = 150.0,
            bwd: float = 100.0, acc: float = 900.0, dec: float = 1100.0, R: float = 14.0,
             obstacles=()):
        """One frame of tank kinematics (mirrors the engine, grid specialised)."""
        angle = (angle + turn * turn_speed * dt) % TAU
        # speed inertia
        target = fwd if move > 0 else (-bwd if move < 0 else 0.0)
        v = speed
        if target == 0.0:
            dv = dec * dt
            v = 0.0 if abs(v) <= dv else v - math.copysign(dv, v)
        elif v == 0.0 or (v * target) > 0.0:
            rate = acc if abs(target) > abs(v) else dec
            delta = target - v
            step = rate * dt
            v = target if abs(delta) <= step else v + math.copysign(step, delta)
        else:
            t_zero = abs(v) / dec
            if dt <= t_zero:
                v = v - math.copysign(dec * dt, v)
            else:
                a_step = acc * (dt - t_zero)
                v = target if a_step >= abs(target) else math.copysign(a_step, target)
        ux = math.cos(angle)
        uy = math.sin(angle)
        nx = x + ux * v * dt
        ny = y + uy * v * dt
        px, py = nx, ny
        if obstacles:
            for (ox, oy, orad) in obstacles:
                min_d = R + orad
                dx = nx - ox
                dy = ny - oy
                d2 = dx * dx + dy * dy
                if d2 < min_d * min_d:
                    d = math.sqrt(d2)
                    if d > 1e-9:
                        nx += (dx / d) * (min_d - d)
                        ny += (dy / d) * (min_d - d)
        nx, ny = self.resolve(nx, ny, R)
        if obstacles:
            for (ox, oy, orad) in obstacles:
                min_d = R + orad
                dx = nx - ox
                dy = ny - oy
                if dx * dx + dy * dy < (min_d - 1e-4) * (min_d - 1e-4):
                    # wedged: engine reverts the whole displacement
                    return x, y, angle, 0.0
        ach = ((nx - x) * ux + (ny - y) * uy) / dt
        if v >= 0.0:
            v = max(0.0, min(v, ach))
        else:
            v = min(0.0, max(v, ach))
        return nx, ny, angle, v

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


def _corner_push(x: float, y: float, cx: float, cy: float, R: float, sx: float, sy: float, R2: float):
    dx = x - cx
    dy = y - cy
    d2 = dx * dx + dy * dy
    if d2 >= R2:
        return x, y
    d = math.sqrt(d2)
    if d < 1e-9:
        k = R * 0.70710678
        return cx + sx * k, cy + sy * k
    return cx + dx / d * R, cy + dy / d * R


def _norm(ux: float, uy: float):
    L = math.hypot(ux, uy)
    if L < 1e-12:
        return 1.0, 0.0
    return ux / L, uy / L


def _seg_ray(px, py, dx, dy, x1, y1, x2, y2):
    """Ray p + t*(dx, dy) vs segment; returns (t, nx, ny) or None."""
    wx = x2 - x1
    wy = y2 - y1
    denom = dx * wy - dy * wx
    if abs(denom) < 1e-12:
        return None
    qx = x1 - px
    qy = y1 - py
    t = (qx * wy - qy * wx) / denom
    u = (qx * dy - qy * dx) / denom
    if -1e-9 <= u <= 1.0 + 1e-9 and 0.0 <= t:
        L = math.hypot(wx, wy)
        nx = -wy / L
        ny = wx / L
        if nx * dx + ny * dy > 0.0:
            nx = -nx
            ny = -ny
        return (t, nx, ny)
    return None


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

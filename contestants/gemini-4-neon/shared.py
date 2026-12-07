from __future__ import annotations

"""Shared spatial, ballistics, and kinematics utilities for contestant 'gemini-4-neon'.

Used by bot_free_for_all.py (and retains wrap_angle for bot_deathmatch.py).
"""

from collections import deque
import math
from typing import Any, Sequence

from arena_physics import (
    CircleTarget,
    WallLike,
    advance_tank_speed,
    can_bullet_hit_target,
    can_laser_hit_target,
    cell_center,
    closest_point_on_segment,
    resolve_circle_walls,
    segment_circle_intersection,
    segment_intersection,
    step_bullet_ccd,
    step_tank_kinematics_inertial,
    trace_laser_beam,
    trace_muzzle_spawn,
    world_to_cell,
)

EPS = 1e-9
CORNER_EPS = 1e-5
RAY_NUDGE = 1e-4


def wrap_angle(angle: float) -> float:
    """Wrap an angle in radians to [-pi, pi)."""
    return (angle + math.pi) % math.tau - math.pi


def clamp(val: float, lo: float, hi: float) -> float:
    if val < lo:
        return lo
    if val > hi:
        return hi
    return val


class RaySegment:
    """A single straight-line segment of a traced bullet or laser trajectory."""

    __slots__ = ("x0", "y0", "x1", "y1", "vx", "vy", "t0", "t1", "bounce_idx")

    def __init__(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        vx: float,
        vy: float,
        t0: float,
        t1: float,
        bounce_idx: int,
    ) -> None:
        self.x0 = x0
        self.y0 = y0
        self.x1 = x1
        self.y1 = y1
        self.vx = vx
        self.vy = vy
        self.t0 = t0
        self.t1 = t1
        self.bounce_idx = bounce_idx


class BulletTrack:
    """Predicted multi-bounce trajectory of a live bullet."""

    __slots__ = (
        "bullet_id",
        "owner_id",
        "start_age",
        "bounces_already",
        "speed",
        "segments",
        "min_x",
        "min_y",
        "max_x",
        "max_y",
    )

    def __init__(
        self,
        bullet_id: str,
        owner_id: str,
        start_age: float,
        bounces_already: int,
        speed: float,
        segments: list[RaySegment],
        min_x: float,
        min_y: float,
        max_x: float,
        max_y: float,
    ) -> None:
        self.bullet_id = bullet_id
        self.owner_id = owner_id
        self.start_age = start_age
        self.bounces_already = bounces_already
        self.speed = speed
        self.segments = segments
        self.min_x = min_x
        self.min_y = min_y
        self.max_x = max_x
        self.max_y = max_y


class ArenaMap:
    """Fast grid-aligned maze graph, local wall index, and exact Grid-DDA raycaster.

    Rebuilds automatically whenever the wall set changes (round start or FINAL SHOWDOWN).
    Falls back seamlessly to spatial-bucketed exact segment raycasting if any wall is non-grid.
    """

    def __init__(self) -> None:
        self.cols: int = 0
        self.rows: int = 0
        self.cell_size: float = 100.0
        self.inv_cell_size: float = 0.01
        self.width: float = 1600.0
        self.height: float = 1100.0
        self.wall_sig: tuple[Any, ...] = ()
        self.walls: tuple[WallLike, ...] = ()
        self.is_grid_aligned: bool = False

        # h_wall[r][c]: horizontal wall at y = r * cs, x in [c*cs, (c+1)*cs]
        # size: (rows + 1) x cols
        self.h_wall: list[list[bool]] = []
        # v_wall[r][c]: vertical wall at x = c * cs, y in [r*cs, (r+1)*cs]
        # size: rows x (cols + 1)
        self.v_wall: list[list[bool]] = []
        # corner_solid[r][c]: whether any wall touches grid vertex (c*cs, r*cs)
        # size: (rows + 1) x (cols + 1)
        self.corner_solid: list[list[bool]] = []

        # Graph adjacency indexed by flat cell id cid = r * cols + c
        self.neighbors: list[tuple[int, ...]] = []
        self.degree: list[int] = []

        # Local wall buckets for O(1) tank kinematics & muzzle checks
        self.cell_walls_1x1: list[tuple[WallLike, ...]] = []
        self.cell_walls_3x3: list[tuple[WallLike, ...]] = []

        # All-pairs shortest path distance table (flat 176x176, built once per wall set)
        self.apsp_dist: list[list[int]] = []
        self.use_manhattan_apsp: bool = False

    def _compute_sig(
        self,
        walls: Sequence[WallLike],
        cols: int,
        rows: int,
        cell_size: float,
    ) -> tuple[Any, ...]:
        n = len(walls)
        if n == 0:
            return (0, cols, rows, cell_size)
        w0 = walls[0]
        wm = walls[n >> 1]
        w1 = walls[-1]
        return (
            n,
            cols,
            rows,
            round(cell_size, 3),
            round(w0.x1, 1),
            round(w0.y1, 1),
            round(w0.x2, 1),
            round(w0.y2, 1),
            round(wm.x1, 1),
            round(wm.y1, 1),
            round(wm.x2, 1),
            round(wm.y2, 1),
            round(w1.x1, 1),
            round(w1.y1, 1),
            round(w1.x2, 1),
            round(w1.y2, 1),
        )

    def ensure_updated(
        self,
        walls: Sequence[WallLike],
        cols: int,
        rows: int,
        cell_size: float,
        open_arena: bool = False,
    ) -> bool:
        """Rebuild spatial structures if walls/map changed. Returns True if rebuilt."""
        sig = self._compute_sig(walls, cols, rows, cell_size)
        if sig == self.wall_sig and open_arena == self.use_manhattan_apsp:
            return False

        self.wall_sig = sig
        self.cols = int(cols)
        self.rows = int(rows)
        self.cell_size = float(cell_size)
        self.inv_cell_size = 1.0 / self.cell_size
        self.width = self.cols * self.cell_size
        self.height = self.rows * self.cell_size
        self.walls = tuple(walls)

        cs = self.cell_size
        inv_cs = 1.0 / cs

        # Initialize grid wall arrays (outer arena bounds are always solid)
        h_wall = [[False] * self.cols for _ in range(self.rows + 1)]
        v_wall = [[False] * (self.cols + 1) for _ in range(self.rows)]
        for c in range(self.cols):
            h_wall[0][c] = True
            h_wall[self.rows][c] = True
        for r in range(self.rows):
            v_wall[r][0] = True
            v_wall[r][self.cols] = True

        grid_aligned = True
        tol = 1e-2

        for w in self.walls:
            x1, y1, x2, y2 = w.x1, w.y1, w.x2, w.y2
            if abs(y1 - y2) <= tol:
                # Horizontal segment
                rf = y1 * inv_cs
                ri = round(rf)
                if abs(rf - ri) <= tol * inv_cs and 0 <= ri <= self.rows:
                    lo = min(x1, x2) * inv_cs
                    hi = max(x1, x2) * inv_cs
                    c_lo = round(lo)
                    c_hi = round(hi)
                    if abs(lo - c_lo) <= tol * inv_cs and abs(hi - c_hi) <= tol * inv_cs:
                        for c in range(max(0, c_lo), min(self.cols, c_hi)):
                            h_wall[ri][c] = True
                    else:
                        grid_aligned = False
                else:
                    grid_aligned = False
            elif abs(x1 - x2) <= tol:
                # Vertical segment
                cf = x1 * inv_cs
                ci = round(cf)
                if abs(cf - ci) <= tol * inv_cs and 0 <= ci <= self.cols:
                    lo = min(y1, y2) * inv_cs
                    hi = max(y1, y2) * inv_cs
                    r_lo = round(lo)
                    r_hi = round(hi)
                    if abs(lo - r_lo) <= tol * inv_cs and abs(hi - r_hi) <= tol * inv_cs:
                        for r in range(max(0, r_lo), min(self.rows, r_hi)):
                            v_wall[r][ci] = True
                    else:
                        grid_aligned = False
                else:
                    grid_aligned = False
            else:
                grid_aligned = False

        self.h_wall = h_wall
        self.v_wall = v_wall
        self.is_grid_aligned = grid_aligned

        # Precompute solid grid vertices for O(1) fast circle-vs-maze collision
        corner_solid = [[False] * (self.cols + 1) for _ in range(self.rows + 1)]
        for r in range(self.rows + 1):
            for c in range(self.cols + 1):
                solid = False
                if c > 0 and h_wall[r][c - 1]:
                    solid = True
                elif c < self.cols and h_wall[r][c]:
                    solid = True
                elif r > 0 and v_wall[r - 1][c]:
                    solid = True
                elif r < self.rows and v_wall[r][c]:
                    solid = True
                corner_solid[r][c] = solid
        self.corner_solid = corner_solid

        # Build per-cell local wall buckets (with 24px margin for tank radius + barrel)
        n_cells = self.cols * self.rows
        buckets_1: list[list[WallLike]] = [[] for _ in range(n_cells)]
        margin = 24.0
        for w in self.walls:
            wx_min = min(w.x1, w.x2) - margin
            wx_max = max(w.x1, w.x2) + margin
            wy_min = min(w.y1, w.y2) - margin
            wy_max = max(w.y1, w.y2) + margin
            c0 = max(0, int(wx_min * inv_cs))
            c1 = min(self.cols - 1, int(wx_max * inv_cs))
            r0 = max(0, int(wy_min * inv_cs))
            r1 = min(self.rows - 1, int(wy_max * inv_cs))
            for r in range(r0, r1 + 1):
                base = r * self.cols
                for c in range(c0, c1 + 1):
                    buckets_1[base + c].append(w)

        self.cell_walls_1x1 = [tuple(b) for b in buckets_1]

        # Build 3x3 merged unique wall tuples for fast kinematics & muzzle checks
        walls_3x3: list[tuple[WallLike, ...]] = []
        for r in range(self.rows):
            for c in range(self.cols):
                seen_ids: set[int] = set()
                acc: list[WallLike] = []
                for nr in range(max(0, r - 1), min(self.rows, r + 2)):
                    base = nr * self.cols
                    for nc in range(max(0, c - 1), min(self.cols, c + 2)):
                        for w in buckets_1[base + nc]:
                            wid = id(w)
                            if wid not in seen_ids:
                                seen_ids.add(wid)
                                acc.append(w)
                walls_3x3.append(tuple(acc))
        self.cell_walls_3x3 = walls_3x3

        # Build cell adjacency graph
        neighbors: list[tuple[int, ...]] = []
        degree: list[int] = []
        for r in range(self.rows):
            for c in range(self.cols):
                nb: list[int] = []
                if r > 0 and not h_wall[r][c]:
                    nb.append((r - 1) * self.cols + c)
                if r + 1 < self.rows and not h_wall[r + 1][c]:
                    nb.append((r + 1) * self.cols + c)
                if c > 0 and not v_wall[r][c]:
                    nb.append(r * self.cols + (c - 1))
                if c + 1 < self.cols and not v_wall[r][c + 1]:
                    nb.append(r * self.cols + (c + 1))
                neighbors.append(tuple(nb))
                degree.append(len(nb))
        self.neighbors = neighbors
        self.degree = degree

        # Build All-Pairs Shortest Path distances (skipped in open Final Showdown!)
        self.use_manhattan_apsp = open_arena
        if open_arena:
            self.apsp_dist = []
        else:
            self._build_apsp()
        return True

    def _build_apsp(self) -> None:
        n = self.cols * self.rows
        neighbors = self.neighbors
        inf = 9999
        apsp: list[list[int]] = []
        for src in range(n):
            dist = [inf] * n
            dist[src] = 0
            q = [src]
            head = 0
            while head < len(q):
                u = q[head]
                head += 1
                du = dist[u] + 1
                for v in neighbors[u]:
                    if dist[v] == inf:
                        dist[v] = du
                        q.append(v)
            apsp.append(dist)
        self.apsp_dist = apsp

    def cid(self, col: int, row: int) -> int:
        return row * self.cols + col

    def pos_to_cid(self, x: float, y: float) -> int:
        inv_cs = self.inv_cell_size
        c = int(x * inv_cs)
        if c < 0:
            c = 0
        elif c >= self.cols:
            c = self.cols - 1
        r = int(y * inv_cs)
        if r < 0:
            r = 0
        elif r >= self.rows:
            r = self.rows - 1
        return r * self.cols + c

    def cid_to_cell(self, cid: int) -> tuple[int, int]:
        return (cid % self.cols, cid // self.cols)

    def cid_center(self, cid: int) -> tuple[float, float]:
        c = cid % self.cols
        r = cid // self.cols
        return ((c + 0.5) * self.cell_size, (r + 0.5) * self.cell_size)

    def local_walls(self, x: float, y: float) -> tuple[WallLike, ...]:
        if not self.cell_walls_3x3:
            return self.walls
        return self.cell_walls_3x3[self.pos_to_cid(x, y)]

    def maze_dist(self, cid_a: int, cid_b: int) -> int:
        if self.use_manhattan_apsp:
            cols = self.cols
            return abs((cid_a % cols) - (cid_b % cols)) + abs((cid_a // cols) - (cid_b // cols))
        if not self.apsp_dist:
            return 9999
        return self.apsp_dist[cid_a][cid_b]

    def wall_clearance_and_walls(self, x: float, y: float, thresh: float = 26.0) -> tuple[float, int]:
        """Fast O(1) (min_wall_dist, count_of_sides_within_thresh) for corner-trap detection."""
        if not self.is_grid_aligned:
            d = self.wall_clearance(x, y)
            return (d, 1 if d < thresh else 0)

        cs = self.cell_size
        inv_cs = self.inv_cell_size
        c = int(x * inv_cs)
        if c < 0:
            c = 0
        elif c >= self.cols:
            c = self.cols - 1
        r = int(y * inv_cs)
        if r < 0:
            r = 0
        elif r >= self.rows:
            r = self.rows - 1
        x0 = c * cs
        x1 = x0 + cs
        y0 = r * cs
        y1 = y0 + cs

        best = cs
        near_h = False
        near_v = False

        if self.h_wall[r][c]:
            d = y - y0
            if d < best:
                best = d
            if d < thresh:
                near_h = True
        if self.h_wall[r + 1][c]:
            d = y1 - y
            if d < best:
                best = d
            if d < thresh:
                near_h = True
        if self.v_wall[r][c]:
            d = x - x0
            if d < best:
                best = d
            if d < thresh:
                near_v = True
        if self.v_wall[r][c + 1]:
            d = x1 - x
            if d < best:
                best = d
            if d < thresh:
                near_v = True

        cs_arr = self.corner_solid
        if cs_arr[r][c]:
            d = math.hypot(x - x0, y - y0)
            if d < best:
                best = d
        if cs_arr[r][c + 1]:
            d = math.hypot(x - x1, y - y0)
            if d < best:
                best = d
        if cs_arr[r + 1][c]:
            d = math.hypot(x - x0, y - y1)
            if d < best:
                best = d
        if cs_arr[r + 1][c + 1]:
            d = math.hypot(x - x1, y - y1)
            if d < best:
                best = d

        # near_sides == 2 means pinned in an orthogonal concave corner (both H and V walls close!)
        near_sides = (1 if near_h else 0) + (1 if near_v else 0)
        return (best, near_sides)

    def wall_clearance(self, x: float, y: float) -> float:
        """Fast O(1) distance from (x, y) to the nearest wall or solid wall endpoint."""
        if not self.is_grid_aligned:
            best = min(x, y, self.width - x, self.height - y)
            for w in self.local_walls(x, y):
                cx, cy = closest_point_on_segment(x, y, w.x1, w.y1, w.x2, w.y2)
                d = math.hypot(x - cx, y - cy)
                if d < best:
                    best = d
            return best

        cs = self.cell_size
        inv_cs = self.inv_cell_size
        c = int(x * inv_cs)
        if c < 0:
            c = 0
        elif c >= self.cols:
            c = self.cols - 1
        r = int(y * inv_cs)
        if r < 0:
            r = 0
        elif r >= self.rows:
            r = self.rows - 1
        x0 = c * cs
        x1 = x0 + cs
        y0 = r * cs
        y1 = y0 + cs

        best = cs
        if self.h_wall[r][c]:
            d = y - y0
            if d < best:
                best = d
        if self.h_wall[r + 1][c]:
            d = y1 - y
            if d < best:
                best = d
        if self.v_wall[r][c]:
            d = x - x0
            if d < best:
                best = d
        if self.v_wall[r][c + 1]:
            d = x1 - x
            if d < best:
                best = d

        # Check 4 cell corners if solid
        cs_arr = self.corner_solid
        if cs_arr[r][c]:
            d = math.hypot(x - x0, y - y0)
            if d < best:
                best = d
        if cs_arr[r][c + 1]:
            d = math.hypot(x - x1, y - y0)
            if d < best:
                best = d
        if cs_arr[r + 1][c]:
            d = math.hypot(x - x0, y - y1)
            if d < best:
                best = d
        if cs_arr[r + 1][c + 1]:
            d = math.hypot(x - x1, y - y1)
            if d < best:
                best = d
        return best

    def step_tank_fast(
        self,
        x: float,
        y: float,
        angle: float,
        current_speed: float,
        move: int,
        turn: int,
        dt: float,
        tank_radius: float = 14.0,
        forward_speed: float = 150.0,
        backward_speed: float = 100.0,
        acceleration: float = 900.0,
        deceleration: float = 1100.0,
        turn_speed: float = 3.4,
        obstacles: Sequence[CircleTarget] = (),
    ) -> tuple[float, float, float, float]:
        """Ultra-fast exact 1:1 grid-aligned inertial tank kinematics."""
        if not self.is_grid_aligned:
            return step_tank_kinematics_inertial(
                x,
                y,
                angle,
                current_speed,
                move,
                turn,
                self.local_walls(x, y),
                self.width,
                self.height,
                dt,
                tank_radius=tank_radius,
                forward_speed=forward_speed,
                backward_speed=backward_speed,
                acceleration=acceleration,
                deceleration=deceleration,
                turn_speed=turn_speed,
                relaxation_passes=3,
                obstacles=obstacles,
            )

        new_angle = (angle + turn * turn_speed * dt) % math.tau

        # Inlined advance_tank_speed (100% bit-exact with arena_physics.advance_tank_speed)
        target = forward_speed if move > 0 else (-backward_speed if move < 0 else 0.0)
        if acceleration <= 0.0 or deceleration <= 0.0 or dt <= 0.0:
            new_speed = target
        elif target == 0.0:
            dv = deceleration * dt
            if abs(current_speed) <= dv:
                new_speed = 0.0
            else:
                new_speed = current_speed - (dv if current_speed > 0.0 else -dv)
        elif current_speed == 0.0 or (current_speed * target) > 0.0:
            rate = acceleration if abs(target) > abs(current_speed) else deceleration
            delta = target - current_speed
            step = rate * dt
            if abs(delta) <= step:
                new_speed = target
            else:
                new_speed = current_speed + (step if delta > 0.0 else -step)
        else:
            t_zero = abs(current_speed) / deceleration
            if dt <= t_zero:
                dv = deceleration * dt
                new_speed = current_speed - (dv if current_speed > 0.0 else -dv)
            else:
                accel_step = acceleration * (dt - t_zero)
                if accel_step >= abs(target):
                    new_speed = target
                else:
                    new_speed = accel_step if target > 0.0 else -accel_step

        ux = math.cos(new_angle)
        uy = math.sin(new_angle)
        nx = x + ux * new_speed * dt
        ny = y + uy * new_speed * dt

        cs = self.cell_size
        inv_cs = self.inv_cell_size
        cols = self.cols
        rows = self.rows
        rad = tank_radius

        # Starting cell
        pc = int(x * inv_cs)
        if pc < 0:
            pc = 0
        elif pc >= cols:
            pc = cols - 1
        pr = int(y * inv_cs)
        if pr < 0:
            pr = 0
        elif pr >= rows:
            pr = rows - 1
        px0 = pc * cs
        px1 = px0 + cs
        py0 = pr * cs
        py1 = py0 + cs

        # Exact interior fast-path: if tank stays >= rad inside cell borders and no obstacles,
        # no wall or corner vertex can possibly collide -> skip all wall resolution passes!
        if (
            not obstacles
            and px0 + rad <= nx <= px1 - rad
            and py0 + rad <= ny <= py1 - rad
        ):
            return (nx, ny, new_angle, new_speed)

        h_wall = self.h_wall
        v_wall = self.v_wall
        corner_solid = self.corner_solid
        rad_sq = rad * rad
        w_lim = self.width - rad
        h_lim = self.height - rad

        # 2 passes suffice for axis-aligned maze walls + corners + obstacles
        passes = 3 if obstacles else 2
        for _ in range(passes):
            if obstacles:
                for obs in obstacles:
                    md = rad + obs.radius
                    dx = nx - obs.x
                    dy = ny - obs.y
                    d2 = dx * dx + dy * dy
                    if d2 < md * md:
                        if d2 > 1e-12:
                            d = math.sqrt(d2)
                            push = md - d
                            nx += (dx / d) * push
                            ny += (dy / d) * push
                        else:
                            nx = obs.x + md

            # First enforce solid walls of starting cell (prevents crossing a wall into wrong side)
            if h_wall[pr][pc] and ny < py0 + rad:
                ny = py0 + rad
            if h_wall[pr + 1][pc] and ny > py1 - rad:
                ny = py1 - rad
            if v_wall[pr][pc] and nx < px0 + rad:
                nx = px0 + rad
            if v_wall[pr][pc + 1] and nx > px1 - rad:
                nx = px1 - rad

            c = int(nx * inv_cs)
            if c < 0:
                c = 0
            elif c >= cols:
                c = cols - 1
            r = int(ny * inv_cs)
            if r < 0:
                r = 0
            elif r >= rows:
                r = rows - 1

            x0 = c * cs
            x1 = x0 + cs
            y0 = r * cs
            y1 = y0 + cs

            # Cell edges of current cell
            if h_wall[r][c] and ny < y0 + rad:
                ny = y0 + rad
            if h_wall[r + 1][c] and ny > y1 - rad:
                ny = y1 - rad
            if v_wall[r][c] and nx < x0 + rad:
                nx = x0 + rad
            if v_wall[r][c + 1] and nx > x1 - rad:
                nx = x1 - rad

            # Corner vertex pushes (for protruding wall endpoints)
            if ny - y0 < rad:
                if nx - x0 < rad and corner_solid[r][c]:
                    dx = nx - x0
                    dy = ny - y0
                    d2 = dx * dx + dy * dy
                    if 1e-12 < d2 < rad_sq:
                        d = math.sqrt(d2)
                        s = rad / d
                        nx = x0 + dx * s
                        ny = y0 + dy * s
                if x1 - nx < rad and corner_solid[r][c + 1]:
                    dx = nx - x1
                    dy = ny - y0
                    d2 = dx * dx + dy * dy
                    if 1e-12 < d2 < rad_sq:
                        d = math.sqrt(d2)
                        s = rad / d
                        nx = x1 + dx * s
                        ny = y0 + dy * s
            if y1 - ny < rad:
                if nx - x0 < rad and corner_solid[r + 1][c]:
                    dx = nx - x0
                    dy = ny - y1
                    d2 = dx * dx + dy * dy
                    if 1e-12 < d2 < rad_sq:
                        d = math.sqrt(d2)
                        s = rad / d
                        nx = x0 + dx * s
                        ny = y1 + dy * s
                if x1 - nx < rad and corner_solid[r + 1][c + 1]:
                    dx = nx - x1
                    dy = ny - y1
                    d2 = dx * dx + dy * dy
                    if 1e-12 < d2 < rad_sq:
                        d = math.sqrt(d2)
                        s = rad / d
                        nx = x1 + dx * s
                        ny = y1 + dy * s

            if nx < rad:
                nx = rad
            elif nx > w_lim:
                nx = w_lim
            if ny < rad:
                ny = rad
            elif ny > h_lim:
                ny = h_lim

        if obstacles:
            for obs in obstacles:
                thresh = max(0.0, rad + obs.radius - 1e-4)
                new_d2 = (nx - obs.x) ** 2 + (ny - obs.y) ** 2
                if new_d2 < thresh * thresh:
                    prev_d2 = (x - obs.x) ** 2 + (y - obs.y) ** 2
                    if prev_d2 >= thresh * thresh or new_d2 < prev_d2:
                        nx, ny = x, y
                        break

        achieved = ((nx - x) * ux + (ny - y) * uy) / dt
        if new_speed >= 0.0:
            actual_speed = max(0.0, min(new_speed, achieved))
        else:
            actual_speed = min(0.0, max(new_speed, achieved))
        return (nx, ny, new_angle, actual_speed)

    def has_wall_between_points(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
    ) -> bool:
        """Fast exact check whether any wall strictly separates (x1, y1) and (x2, y2)."""
        dx = x2 - x1
        dy = y2 - y1
        dist_sq = dx * dx + dy * dy
        if dist_sq <= EPS * EPS:
            return False

        if not self.is_grid_aligned:
            for w in self.walls:
                res = segment_intersection(x1, y1, dx, dy, w.x1, w.y1, w.x2, w.y2, t_min=0.0)
                if res is not None and 0.0 <= res[0] < 1.0 - EPS:
                    return True
            return False

        cs = self.cell_size
        inv_cs = self.inv_cell_size
        cols = self.cols
        rows = self.rows
        c = int(x1 * inv_cs)
        if c < 0:
            c = 0
        elif c >= cols:
            c = cols - 1
        r = int(y1 * inv_cs)
        if r < 0:
            r = 0
        elif r >= rows:
            r = rows - 1
        end_c = int(x2 * inv_cs)
        if end_c < 0:
            end_c = 0
        elif end_c >= cols:
            end_c = cols - 1
        end_r = int(y2 * inv_cs)
        if end_r < 0:
            end_r = 0
        elif end_r >= rows:
            end_r = rows - 1

        if c == end_c and r == end_r:
            return False

        h_wall = self.h_wall
        v_wall = self.v_wall

        if abs(dx) > EPS:
            step_x = 1 if dx > 0.0 else -1
            next_x = (c + 1) * cs if dx > 0.0 else c * cs
            t_max_x = (next_x - x1) / dx
            t_delta_x = (cs / abs(dx))
        else:
            step_x = 0
            t_max_x = 1e9
            t_delta_x = 1e9

        if abs(dy) > EPS:
            step_y = 1 if dy > 0.0 else -1
            next_y = (r + 1) * cs if dy > 0.0 else r * cs
            t_max_y = (next_y - y1) / dy
            t_delta_y = (cs / abs(dy))
        else:
            step_y = 0
            t_max_y = 1e9
            t_delta_y = 1e9

        for _ in range(cols + rows + 4):
            t_next = t_max_x if t_max_x < t_max_y else t_max_y
            if t_next >= 1.0 - 1e-7:
                return False

            if abs(t_max_x - t_max_y) <= 1e-6:
                # Diagonal vertex crossing
                vc = c + 1 if step_x > 0 else c
                hr = r + 1 if step_y > 0 else r
                nc = c + step_x
                nr = r + step_y
                if nc < 0 or nc >= cols or nr < 0 or nr >= rows:
                    return True
                # Any wall touching this corner on our side or destination side blocks LOS
                if v_wall[r][vc] or h_wall[hr][c] or v_wall[nr][vc] or h_wall[hr][nc]:
                    return True
                c = nc
                r = nr
                t_max_x += t_delta_x
                t_max_y += t_delta_y
            elif t_max_x < t_max_y:
                vc = c + 1 if step_x > 0 else c
                if v_wall[r][vc]:
                    return True
                c += step_x
                if c < 0 or c >= cols:
                    return True
                t_max_x += t_delta_x
            else:
                hr = r + 1 if step_y > 0 else r
                if h_wall[hr][c]:
                    return True
                r += step_y
                if r < 0 or r >= rows:
                    return True
                t_max_y += t_delta_y

            if c == end_c and r == end_r:
                return False
        return False

    def trace_ray_dda(
        self,
        ox: float,
        oy: float,
        vx: float,
        vy: float,
        max_time: float,
        max_bounces: int,
    ) -> list[RaySegment]:
        """Ultra-fast exact grid-DDA reflective ray tracer matching arena_physics.

        Traces a ray starting at (ox, oy) with velocity (vx, vy) for up to max_time
        seconds and up to max_bounces reflections. Returns list of RaySegment.
        """
        speed = math.hypot(vx, vy)
        if speed <= EPS or max_time <= EPS:
            return []

        if not self.is_grid_aligned:
            return self._trace_ray_fallback(ox, oy, vx, vy, max_time, max_bounces)

        cs = self.cell_size
        inv_cs = self.inv_cell_size
        cols = self.cols
        rows = self.rows
        h_wall = self.h_wall
        v_wall = self.v_wall

        cx = ox if ox > 1e-3 else 1e-3
        if cx > self.width - 1e-3:
            cx = self.width - 1e-3
        cy = oy if oy > 1e-3 else 1e-3
        if cy > self.height - 1e-3:
            cy = self.height - 1e-3
        cvx = float(vx)
        cvy = float(vy)

        c = int(cx * inv_cs)
        if c < 0:
            c = 0
        elif c >= cols:
            c = cols - 1
        r = int(cy * inv_cs)
        if r < 0:
            r = 0
        elif r >= rows:
            r = rows - 1

        t_elapsed = 0.0
        bounces = 0
        segments: list[RaySegment] = []

        seg_start_x = cx
        seg_start_y = cy
        seg_start_t = 0.0

        # Guard against infinite loops on degenerate paths
        max_steps = int((speed * max_time) * inv_cs * 2.5) + max_bounces * 4 + 24

        for _ in range(max_steps):
            rem_t = max_time - t_elapsed
            if rem_t <= 1e-7:
                break

            if abs(cvx) > EPS:
                step_x = 1 if cvx > 0.0 else -1
                edge_x = (c + 1) * cs if cvx > 0.0 else c * cs
                tx = (edge_x - cx) / cvx
                if tx < 0.0:
                    tx = 0.0
            else:
                step_x = 0
                tx = 1e18

            if abs(cvy) > EPS:
                step_y = 1 if cvy > 0.0 else -1
                edge_y = (r + 1) * cs if cvy > 0.0 else r * cs
                ty = (edge_y - cy) / cvy
                if ty < 0.0:
                    ty = 0.0
            else:
                step_y = 0
                ty = 1e18

            t_hit = tx if tx < ty else ty

            if t_hit >= rem_t:
                end_x = cx + cvx * rem_t
                end_y = cy + cvy * rem_t
                segments.append(
                    RaySegment(
                        seg_start_x,
                        seg_start_y,
                        end_x,
                        end_y,
                        cvx,
                        cvy,
                        seg_start_t,
                        max_time,
                        bounces,
                    )
                )
                break

            t_elapsed += t_hit
            hx = cx + cvx * t_hit
            hy = cy + cvy * t_hit

            if abs(tx - ty) <= 1e-6:
                # Corner hit at grid vertex (vc * cs, hr * cs)
                vc = c + 1 if step_x > 0 else c
                hr = r + 1 if step_y > 0 else r
                nc = c + step_x
                nr = r + step_y

                w_vert_same = v_wall[r][vc] if (0 <= r < rows and 0 <= vc <= cols) else True
                w_horz_same = h_wall[hr][c] if (0 <= hr <= rows and 0 <= c < cols) else True
                w_vert_other = v_wall[nr][vc] if (0 <= nr < rows and 0 <= vc <= cols) else True
                w_horz_other = h_wall[hr][nc] if (0 <= hr <= rows and 0 <= nc < cols) else True

                flat_horz = w_horz_same and w_horz_other
                flat_vert = w_vert_same and w_vert_other

                hit_v = w_vert_same or (w_vert_other and not flat_horz)
                hit_h = w_horz_same or (w_horz_other and not flat_vert)

                if not hit_v and not hit_h:
                    # Open corner: pass diagonally into (nc, nr)
                    if 0 <= nc < cols and 0 <= nr < rows:
                        c = nc
                        r = nr
                        cx = hx + step_x * RAY_NUDGE
                        cy = hy + step_y * RAY_NUDGE
                        continue
                    hit_v = True
                    hit_h = True

                # Reflect at corner
                segments.append(
                    RaySegment(
                        seg_start_x,
                        seg_start_y,
                        hx,
                        hy,
                        cvx,
                        cvy,
                        seg_start_t,
                        t_elapsed,
                        bounces,
                    )
                )
                if bounces >= max_bounces:
                    break
                bounces += 1
                if hit_v:
                    cvx = -cvx
                    cx = hx - step_x * RAY_NUDGE
                else:
                    c = nc
                    cx = hx + step_x * RAY_NUDGE
                if hit_h:
                    cvy = -cvy
                    cy = hy - step_y * RAY_NUDGE
                else:
                    r = nr
                    cy = hy + step_y * RAY_NUDGE
                c = max(0, min(cols - 1, c))
                r = max(0, min(rows - 1, r))
                seg_start_x = cx
                seg_start_y = cy
                seg_start_t = t_elapsed

            elif tx < ty:
                # Vertical grid line crossing
                vc = c + 1 if step_x > 0 else c
                if v_wall[r][vc]:
                    segments.append(
                        RaySegment(
                            seg_start_x,
                            seg_start_y,
                            hx,
                            hy,
                            cvx,
                            cvy,
                            seg_start_t,
                            t_elapsed,
                            bounces,
                        )
                    )
                    if bounces >= max_bounces:
                        break
                    bounces += 1
                    cvx = -cvx
                    cx = hx - step_x * RAY_NUDGE
                    cy = hy
                    seg_start_x = cx
                    seg_start_y = cy
                    seg_start_t = t_elapsed
                else:
                    c += step_x
                    if c < 0 or c >= cols:
                        segments.append(
                            RaySegment(
                                seg_start_x,
                                seg_start_y,
                                hx,
                                hy,
                                cvx,
                                cvy,
                                seg_start_t,
                                t_elapsed,
                                bounces,
                            )
                        )
                        break
                    cx = hx + step_x * RAY_NUDGE
                    cy = hy
            else:
                # Horizontal grid line crossing
                hr = r + 1 if step_y > 0 else r
                if h_wall[hr][c]:
                    segments.append(
                        RaySegment(
                            seg_start_x,
                            seg_start_y,
                            hx,
                            hy,
                            cvx,
                            cvy,
                            seg_start_t,
                            t_elapsed,
                            bounces,
                        )
                    )
                    if bounces >= max_bounces:
                        break
                    bounces += 1
                    cvy = -cvy
                    cx = hx
                    cy = hy - step_y * RAY_NUDGE
                    seg_start_x = cx
                    seg_start_y = cy
                    seg_start_t = t_elapsed
                else:
                    r += step_y
                    if r < 0 or r >= rows:
                        segments.append(
                            RaySegment(
                                seg_start_x,
                                seg_start_y,
                                hx,
                                hy,
                                cvx,
                                cvy,
                                seg_start_t,
                                t_elapsed,
                                bounces,
                            )
                        )
                        break
                    cx = hx
                    cy = hy + step_y * RAY_NUDGE

        return segments

    def _trace_ray_fallback(
        self,
        ox: float,
        oy: float,
        vx: float,
        vy: float,
        max_time: float,
        max_bounces: int,
    ) -> list[RaySegment]:
        """Exact fallback using arena_physics.step_bullet_ccd when walls are non-grid."""
        segments: list[RaySegment] = []
        cx, cy, cvx, cvy = ox, oy, vx, vy
        rem_b = max_bounces
        t_cur = 0.0
        b_done = 0
        dt_chunk = 0.25
        while t_cur < max_time - 1e-6:
            dt = min(dt_chunk, max_time - t_cur)
            res = step_bullet_ccd(
                cx, cy, cvx, cvy, rem_b, self.walls, dt, targets=(), max_substeps=8
            )
            pts = res.path_points
            seg_t = t_cur
            spd = max(EPS, math.hypot(cvx, cvy))
            for i in range(len(pts) - 1):
                p0 = pts[i]
                p1 = pts[i + 1]
                d = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
                sdt = d / spd
                svx = (p1[0] - p0[0]) / max(EPS, sdt) if d > EPS else cvx
                svy = (p1[1] - p0[1]) / max(EPS, sdt) if d > EPS else cvy
                segments.append(
                    RaySegment(p0[0], p0[1], p1[0], p1[1], svx, svy, seg_t, seg_t + sdt, b_done)
                )
                seg_t += sdt
                if i + 1 < len(pts) - 1:
                    b_done += 1
            t_cur += dt
            cx, cy, cvx, cvy, rem_b = res.x, res.y, res.vx, res.vy, res.bounces_left
            if res.destroyed_by_bounce_limit:
                break
        return segments

    def build_bullet_track(
        self,
        bullet_id: str,
        owner_id: str,
        x: float,
        y: float,
        vx: float,
        vy: float,
        bounces_left: int,
        age: float,
        max_bounces_total: int,
        bullet_lifetime: float,
        horizon: float,
    ) -> BulletTrack:
        """Predict full future trajectory of an active bullet up to `horizon` seconds."""
        rem_life = max(0.0, bullet_lifetime - age)
        sim_t = min(rem_life, horizon)
        segs = self.trace_ray_dda(x, y, vx, vy, sim_t, bounces_left)
        min_x = max_x = x
        min_y = max_y = y
        for s in segs:
            if s.x0 < min_x:
                min_x = s.x0
            if s.x0 > max_x:
                max_x = s.x0
            if s.x1 < min_x:
                min_x = s.x1
            if s.x1 > max_x:
                max_x = s.x1
            if s.y0 < min_y:
                min_y = s.y0
            if s.y0 > max_y:
                max_y = s.y0
            if s.y1 < min_y:
                min_y = s.y1
            if s.y1 > max_y:
                max_y = s.y1
        return BulletTrack(
            bullet_id=bullet_id,
            owner_id=owner_id,
            start_age=age,
            bounces_already=max(0, max_bounces_total - bounces_left),
            speed=math.hypot(vx, vy),
            segments=segs,
            min_x=min_x,
            min_y=min_y,
            max_x=max_x,
            max_y=max_y,
        )

    def shortest_distances_weighted(
        self,
        sources: Sequence[int],
        cell_cost: Sequence[float],
        blocked: set[int] | None = None,
    ) -> tuple[list[float], list[int]]:
        """Multi-source Dijkstra over the 176-cell maze. Returns (dist, parent)."""
        import heapq

        n = self.cols * self.rows
        inf = 1e9
        dist = [inf] * n
        parent = [-1] * n
        heap: list[tuple[float, int]] = []
        for s in sources:
            if 0 <= s < n and (blocked is None or s not in blocked):
                dist[s] = 0.0
                heapq.heappush(heap, (0.0, s))

        neighbors = self.neighbors
        while heap:
            d, u = heapq.heappop(heap)
            if d > dist[u] + 1e-9:
                continue
            for v in neighbors[u]:
                if blocked is not None and v in blocked:
                    continue
                nd = d + cell_cost[v]
                if nd < dist[v]:
                    dist[v] = nd
                    parent[v] = u
                    heapq.heappush(heap, (nd, v))
        return dist, parent

    def bfs_from_sources(
        self,
        sources: Sequence[int],
        blocked: set[int] | None = None,
    ) -> tuple[list[int], list[int]]:
        """Unweighted multi-source BFS. Returns (dist_cells, nearest_source)."""
        n = self.cols * self.rows
        inf = 9999
        dist = [inf] * n
        src_of = [-1] * n
        q: deque[int] = deque()
        for s in sources:
            if 0 <= s < n and (blocked is None or s not in blocked):
                if dist[s] == inf:
                    dist[s] = 0
                    src_of[s] = s
                    q.append(s)
        neighbors = self.neighbors
        while q:
            u = q.popleft()
            du = dist[u] + 1
            su = src_of[u]
            for v in neighbors[u]:
                if dist[v] == inf and (blocked is None or v not in blocked):
                    dist[v] = du
                    src_of[v] = su
                    q.append(v)
        return dist, src_of


def min_dist_sq_moving_points(
    px0: float,
    py0: float,
    pvx: float,
    pvy: float,
    bx0: float,
    by0: float,
    bvx: float,
    bvy: float,
    dt: float,
) -> tuple[float, float]:
    """Minimum squared distance between two linearly moving points over [0, dt].

    Returns (min_dist_sq, t_rel_at_min).
    """
    rx = px0 - bx0
    ry = py0 - by0
    vx = pvx - bvx
    vy = pvy - bvy
    vv = vx * vx + vy * vy
    if vv <= 1e-9 or dt <= 0.0:
        return (rx * rx + ry * ry, 0.0)
    t = -(rx * vx + ry * vy) / vv
    if t < 0.0:
        t = 0.0
    elif t > dt:
        t = dt
    dx = rx + vx * t
    dy = ry + vy * t
    return (dx * dx + dy * dy, t)


def min_dist_sq_point_segment(
    px: float,
    py: float,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
) -> tuple[float, float]:
    """Minimum squared distance from point (px, py) to segment (x0,y0)-(x1,y1).

    Returns (dist_sq, frac in [0, 1]).
    """
    dx = x1 - x0
    dy = y1 - y0
    l2 = dx * dx + dy * dy
    if l2 <= 1e-9:
        return ((px - x0) ** 2 + (py - y0) ** 2, 0.0)
    s = ((px - x0) * dx + (py - y0) * dy) / l2
    if s < 0.0:
        s = 0.0
    elif s > 1.0:
        s = 1.0
    qx = x0 + s * dx
    qy = y0 + s * dy
    return ((px - qx) ** 2 + (py - qy) ** 2, s)


def solve_lead_intercept(
    ox: float,
    oy: float,
    tx: float,
    ty: float,
    tvx: float,
    tvy: float,
    proj_speed: float,
    max_t: float = 1.6,
) -> tuple[float, float, float] | None:
    """Solve exact intercept (pred_x, pred_y, t_hit) for projectile speed `proj_speed`."""
    rx = tx - ox
    ry = ty - oy
    a = tvx * tvx + tvy * tvy - proj_speed * proj_speed
    b = 2.0 * (rx * tvx + ry * tvy)
    c = rx * rx + ry * ry

    t_hit: float | None = None
    if abs(a) <= 1e-6:
        if abs(b) > 1e-6:
            t = -c / b
            if 0.0 <= t <= max_t:
                t_hit = t
    else:
        disc = b * b - 4.0 * a * c
        if disc >= 0.0:
            sq = math.sqrt(disc)
            t1 = (-b - sq) / (2.0 * a)
            t2 = (-b + sq) / (2.0 * a)
            cands = [t for t in (t1, t2) if 0.0 <= t <= max_t]
            if cands:
                t_hit = min(cands)
    if t_hit is None:
        return None
    return (tx + tvx * t_hit, ty + tvy * t_hit, t_hit)

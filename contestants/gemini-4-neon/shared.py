from __future__ import annotations

"""Shared spatial, ballistics, and kinematics utilities for contestant 'gemini-4-neon'.

Used by bot_free_for_all.py (and retains wrap_angle for bot_deathmatch.py).
"""

from collections import deque
import math
from typing import Any, Sequence

from arena_physics import (
    CircleTarget,
    CompiledWalls,
    WallLike,
    advance_tank_speed,
    can_bullet_hit_target,
    can_laser_hit_target,
    cell_center,
    closest_point_on_segment,
    compile_walls,
    resolve_circle_walls,
    segment_circle_intersection,
    segment_hits_any_wall,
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
        self.compiled_walls: CompiledWalls | None = None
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
        self.walls = walls if isinstance(walls, tuple) else tuple(walls)
        self.compiled_walls = compile_walls(self.walls)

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
        self.cell_walls_1x1 = []
        self.cell_walls_3x3 = []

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

    def local_walls(self, x: float, y: float) -> Any:
        return self.compiled_walls if self.compiled_walls is not None else self.walls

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
        """1:1 native C++17 inertial tank kinematics."""
        cw = self.compiled_walls if self.compiled_walls is not None else self.walls
        return step_tank_kinematics_inertial(
            x,
            y,
            angle,
            current_speed,
            move,
            turn,
            cw,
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

    def has_wall_between_points(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
    ) -> bool:
        """1:1 native C++17 line-of-sight wall occlusion check (~0.16 us)."""
        cw = self.compiled_walls if self.compiled_walls is not None else self.walls
        return segment_hits_any_wall(x1, y1, x2, y2, cw)

    def trace_ray_dda(
        self,
        ox: float,
        oy: float,
        vx: float,
        vy: float,
        max_time: float,
        max_bounces: int,
    ) -> list[RaySegment]:
        """1:1 native C++17 reflective bullet ray tracer via single-call step_bullet_ccd."""
        speed = math.hypot(vx, vy)
        if speed <= EPS or max_time <= EPS:
            return []
        cw = self.compiled_walls if self.compiled_walls is not None else self.walls
        res = step_bullet_ccd(
            ox,
            oy,
            vx,
            vy,
            max_bounces,
            cw,
            max_time,
            targets=(),
            max_substeps=max(8, max_bounces + 4),
        )
        pts = res.path_points
        n_pts = len(pts)
        if n_pts < 2:
            return []
        segments: list[RaySegment] = []
        inv_spd = 1.0 / speed
        t_cur = 0.0
        for i in range(n_pts - 1):
            x0, y0 = pts[i]
            x1, y1 = pts[i + 1]
            dx = x1 - x0
            dy = y1 - y0
            d = math.hypot(dx, dy)
            if d <= 1e-9:
                continue
            sdt = d * inv_spd
            scale = speed / d
            segments.append(
                RaySegment(x0, y0, x1, y1, dx * scale, dy * scale, t_cur, t_cur + sdt, i)
            )
            t_cur += sdt
        return segments

    def trace_laser_segments(
        self,
        ox: float,
        oy: float,
        angle: float,
        max_length: float,
        max_bounces: int,
    ) -> list[RaySegment]:
        """1:1 native C++17 reflective laser ray tracer."""
        cw = self.compiled_walls if self.compiled_walls is not None else self.walls
        res = trace_laser_beam(
            ox, oy, angle, cw, targets=(), max_length=max_length, max_bounces=max_bounces
        )
        pts = res.points
        n_pts = len(pts)
        if n_pts < 2:
            return []
        segments: list[RaySegment] = []
        dist_cur = 0.0
        for i in range(n_pts - 1):
            x0, y0 = pts[i]
            x1, y1 = pts[i + 1]
            dx = x1 - x0
            dy = y1 - y0
            d = math.hypot(dx, dy)
            if d <= 1e-9:
                continue
            inv_d = 1.0 / d
            segments.append(
                RaySegment(x0, y0, x1, y1, dx * inv_d, dy * inv_d, dist_cur, dist_cur + d, i)
            )
            dist_cur += d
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

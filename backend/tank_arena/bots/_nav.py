from __future__ import annotations

from collections import deque
import heapq
import math
from typing import Iterable, Sequence

from tank_arena.sdk import Observation
from tank_arena.sdk.physics import (
    CompiledWalls,
    cell_center,
    compile_walls,
    segment_hits_any_wall,
    world_to_cell,
)

from ._params import FastWall, wrap_angle

Cell = tuple[int, int]


class MazeNav:
    """Cached maze topology, pathfinding, corridor smoothing, and wall queries."""

    def __init__(self) -> None:
        self.cols: int = 0
        self.rows: int = 0
        self.cell_size: float = 100.0
        self.arena_width: float = 700.0
        self.arena_height: float = 500.0
        self.walls: tuple[FastWall, ...] = ()
        self.compiled_walls: CompiledWalls = compile_walls(())
        self.walls_version: int = 0
        self._wall_sig: tuple[int, int, float, int] | None = None
        self.adj: dict[Cell, tuple[Cell, ...]] = {}
        self.degree: dict[Cell, int] = {}
        self._unweighted_path_cache: dict[tuple[Cell, Cell], tuple[Cell, ...]] = {}
        self._weighted_path_cache: dict[tuple[Cell, Cell], tuple[Cell, ...]] = {}
        self._weighted_hz_sig: set[Cell] = set()
        self._weighted_wn_sig: set[Cell] = set()

    def reset(self) -> None:
        self._wall_sig = None
        self.walls = ()
        self.compiled_walls = compile_walls(())
        self.walls_version += 1
        self._unweighted_path_cache.clear()
        self._weighted_path_cache.clear()
        self._weighted_hz_sig.clear()
        self._weighted_wn_sig.clear()

    def sync(self, obs: Observation) -> None:
        mi = obs.map_info
        sig = (mi.cols, mi.rows, float(mi.cell_size), len(obs.walls))
        if sig == self._wall_sig:
            return
        self._wall_sig = sig
        self.cols = mi.cols
        self.rows = mi.rows
        self.cell_size = float(mi.cell_size)
        self.arena_width = self.cols * self.cell_size
        self.arena_height = self.rows * self.cell_size
        self.walls = tuple(FastWall(w.x1, w.y1, w.x2, w.y2) for w in obs.walls)
        self.compiled_walls = compile_walls(self.walls)
        self.walls_version += 1
        self._unweighted_path_cache.clear()
        self._weighted_path_cache.clear()
        self._weighted_hz_sig.clear()
        self._weighted_wn_sig.clear()
        self._rebuild_graph()

    def _rebuild_graph(self) -> None:
        adj: dict[Cell, list[Cell]] = {
            (c, r): [] for c in range(self.cols) for r in range(self.rows)
        }
        cs = self.cell_size
        cwalls = self.compiled_walls
        for c in range(self.cols):
            for r in range(self.rows):
                cx, cy = cell_center(c, r, cs)
                if c + 1 < self.cols:
                    nx, ny = cell_center(c + 1, r, cs)
                    if not segment_hits_any_wall(cx, cy, nx, ny, cwalls):
                        adj[(c, r)].append((c + 1, r))
                        adj[(c + 1, r)].append((c, r))
                if r + 1 < self.rows:
                    nx, ny = cell_center(c, r + 1, cs)
                    if not segment_hits_any_wall(cx, cy, nx, ny, cwalls):
                        adj[(c, r)].append((c, r + 1))
                        adj[(c, r + 1)].append((c, r))
        self.adj = {cell: tuple(nbs) for cell, nbs in adj.items()}
        self.degree = {cell: len(nbs) for cell, nbs in self.adj.items()}

    def cell_of(self, x: float, y: float) -> Cell:
        return world_to_cell(x, y, self.cols, self.rows, self.cell_size)

    def center_of(self, cell: Cell) -> tuple[float, float]:
        return cell_center(cell[0], cell[1], self.cell_size)

    def local_walls(self, x: float, y: float, radius: float) -> tuple[FastWall, ...]:
        min_x = x - radius
        max_x = x + radius
        min_y = y - radius
        max_y = y + radius
        return tuple(
            w
            for w in self.walls
            if w.max_x >= min_x and w.min_x <= max_x and w.max_y >= min_y and w.min_y <= max_y
        )

    def has_los(self, x1: float, y1: float, x2: float, y2: float) -> bool:
        return not segment_hits_any_wall(x1, y1, x2, y2, self.compiled_walls)

    def has_clear_corridor(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        clearance: float,
    ) -> bool:
        """Check whether a tank of radius `clearance` can drive straight without clipping walls."""
        dx = x2 - x1
        dy = y2 - y1
        dist = math.hypot(dx, dy)
        if dist <= 1e-4:
            return True
        cwalls = self.compiled_walls
        if segment_hits_any_wall(x1, y1, x2, y2, cwalls):
            return False
        nx = -dy / dist * clearance
        ny = dx / dist * clearance
        if segment_hits_any_wall(x1 + nx, y1 + ny, x2 + nx, y2 + ny, cwalls):
            return False
        if segment_hits_any_wall(x1 - nx, y1 - ny, x2 - nx, y2 - ny, cwalls):
            return False
        return True

    def bfs_distances(
        self,
        start: Cell,
        blocked: set[Cell] | None = None,
    ) -> dict[Cell, int]:
        dist: dict[Cell, int] = {start: 0}
        q: deque[Cell] = deque([start])
        while q:
            cur = q.popleft()
            d = dist[cur] + 1
            for nb in self.adj.get(cur, ()):
                if nb in dist:
                    continue
                if blocked and nb in blocked:
                    continue
                dist[nb] = d
                q.append(nb)
        return dist

    def shortest_path(
        self,
        start: Cell,
        goal: Cell,
        hazard_cells: set[Cell] | None = None,
        warning_cells: set[Cell] | None = None,
    ) -> list[Cell]:
        """Weighted shortest path that strongly avoids hazard & warning cells."""
        if start == goal:
            return [start]
        if not hazard_cells and not warning_cells:
            key = (start, goal)
            cached = self._unweighted_path_cache.get(key)
            if cached is not None:
                return list(cached)
            parent: dict[Cell, Cell | None] = {start: None}
            q: deque[Cell] = deque([start])
            while q:
                cur = q.popleft()
                if cur == goal:
                    break
                for nb in self.adj.get(cur, ()):
                    if nb not in parent:
                        parent[nb] = cur
                        q.append(nb)
            if goal not in parent:
                self._unweighted_path_cache[key] = (start,)
                return [start]
            path: list[Cell] = []
            node: Cell | None = goal
            while node is not None:
                path.append(node)
                node = parent[node]
            path.reverse()
            path_t = tuple(path)
            for i in range(len(path_t) - 1):
                sub_key = (path_t[i], goal)
                if sub_key not in self._unweighted_path_cache:
                    self._unweighted_path_cache[sub_key] = path_t[i:]
            return path

        hz = hazard_cells or set()
        wn = warning_cells or set()
        if hz != self._weighted_hz_sig or wn != self._weighted_wn_sig:
            self._weighted_path_cache.clear()
            self._weighted_hz_sig = set(hz)
            self._weighted_wn_sig = set(wn)
        wkey = (start, goal)
        wcached = self._weighted_path_cache.get(wkey)
        if wcached is not None:
            return list(wcached)
        costs: dict[Cell, float] = {start: 0.0}
        parent_w: dict[Cell, Cell | None] = {start: None}
        pq: list[tuple[float, Cell]] = [(0.0, start)]
        while pq:
            cost, cur = heapq.heappop(pq)
            if cur == goal:
                break
            if cost > costs.get(cur, 1e9):
                continue
            for nb in self.adj.get(cur, ()):
                step = 1.0
                if nb in hz:
                    step = 25.0
                elif nb in wn:
                    step = 6.0
                nc = cost + step
                if nc < costs.get(nb, 1e9):
                    costs[nb] = nc
                    parent_w[nb] = cur
                    heapq.heappush(pq, (nc, nb))

        if goal not in parent_w:
            self._weighted_path_cache[wkey] = (start,)
            return [start]
        path_w: list[Cell] = []
        node_w: Cell | None = goal
        while node_w is not None:
            path_w.append(node_w)
            node_w = parent_w[node_w]
        path_w.reverse()
        path_wt = tuple(path_w)
        for i in range(len(path_wt) - 1):
            sub_wkey = (path_wt[i], goal)
            if sub_wkey not in self._weighted_path_cache:
                self._weighted_path_cache[sub_wkey] = path_wt[i:]
        return path_w

    def find_nearest_safe_cell(
        self,
        start: Cell,
        hazard_cells: set[Cell],
        warning_cells: set[Cell],
        safe_center: Cell,
    ) -> Cell:
        """Find closest cell outside hazard & warning sets, preferring near safe_center."""
        danger = hazard_cells | warning_cells
        if start not in danger:
            return start

        # Weighted Dijkstra from start so we spend minimal time in poison
        costs: dict[Cell, float] = {start: 0.0}
        pq: list[tuple[float, Cell]] = [(0.0, start)]
        best_safe: Cell | None = None
        best_score = 1e9

        while pq:
            cost, cur = heapq.heappop(pq)
            if cost > costs.get(cur, 1e9):
                continue
            if cur not in danger:
                sc_dist = abs(cur[0] - safe_center[0]) + abs(cur[1] - safe_center[1])
                deg_bonus = -0.25 * self.degree.get(cur, 1)
                score = cost + 0.35 * sc_dist + deg_bonus
                if score < best_score:
                    best_score = score
                    best_safe = cur
                # Stop searching much deeper once we found a good safe cell
                if cost > best_score + 4.0:
                    break
                continue
            for nb in self.adj.get(cur, ()):
                step = 4.0 if nb in hazard_cells else (1.5 if nb in warning_cells else 1.0)
                nc = cost + step
                if nc < costs.get(nb, 1e9):
                    costs[nb] = nc
                    heapq.heappush(pq, (nc, nb))

        return best_safe if best_safe is not None else safe_center

    def next_waypoint(
        self,
        me_x: float,
        me_y: float,
        goal_x: float,
        goal_y: float,
        *,
        clearance: float,
        smooth: bool = True,
        hazard_cells: set[Cell] | None = None,
        warning_cells: set[Cell] | None = None,
    ) -> tuple[float, float]:
        """Compute next world waypoint toward (goal_x, goal_y), optionally corner-smoothed."""
        start_cell = self.cell_of(me_x, me_y)
        goal_cell = self.cell_of(goal_x, goal_y)

        if start_cell == goal_cell:
            return (goal_x, goal_y)

        if smooth and (not hazard_cells) and (not warning_cells):
            if self.has_clear_corridor(me_x, me_y, goal_x, goal_y, clearance):
                return (goal_x, goal_y)

        path = self.shortest_path(start_cell, goal_cell, hazard_cells, warning_cells)
        if len(path) <= 1:
            return (goal_x, goal_y)

        if not smooth:
            return self.center_of(path[1])

        # String-pulling: pick furthest point along path with clear corridor and no new danger
        danger = (hazard_cells or set()) | (warning_cells or set())
        candidates: list[tuple[float, float]] = [self.center_of(c) for c in path[1:-1]]
        candidates.append((goal_x, goal_y))

        best_wp = self.center_of(path[1])
        max_lookahead = min(len(candidates), 4)
        for idx in range(max_lookahead - 1, -1, -1):
            wx, wy = candidates[idx]
            # Avoid cutting across a hazard cell diagonally
            mid_cell = self.cell_of((me_x + wx) * 0.5, (me_y + wy) * 0.5)
            if danger and mid_cell in danger and start_cell not in danger:
                continue
            if self.has_clear_corridor(me_x, me_y, wx, wy, clearance):
                best_wp = (wx, wy)
                break
        return best_wp


def steer_to_point(
    me_x: float,
    me_y: float,
    me_angle: float,
    tx: float,
    ty: float,
    *,
    allow_reverse: bool = True,
    stop_dist: float = 10.0,
) -> tuple[int, int]:
    """Return crisp (move, turn) toward (tx, ty)."""
    dx = tx - me_x
    dy = ty - me_y
    dist = math.hypot(dx, dy)
    if dist < stop_dist:
        return (0, 0)

    desired = math.atan2(dy, dx)
    diff = wrap_angle(desired - me_angle)

    # Reverse for short back-up maneuvers when target is nearly behind us
    if allow_reverse and dist < 95.0 and abs(diff) > 2.35:
        rev_diff = wrap_angle(desired + math.pi - me_angle)
        turn = 1 if rev_diff > 0.09 else (-1 if rev_diff < -0.09 else 0)
        move = -1 if abs(rev_diff) < 0.75 else 0
        return (move, turn)

    turn = 1 if diff > 0.08 else (-1 if diff < -0.08 else 0)
    if abs(diff) < 0.95:
        move = 1
    elif abs(diff) < 1.35 and dist > 60.0:
        move = 1
    else:
        move = 0
    return (move, turn)


def best_topology_cells(
    nav: MazeNav,
    safe_center: Cell,
    danger_cells: set[Cell],
    enemy_positions: Iterable[tuple[float, float]],
) -> Cell:
    """Select an advantageous high-connectivity safe cell near safe_center away from crossfire."""
    dist_map = nav.bfs_distances(safe_center, blocked=danger_cells if safe_center not in danger_cells else None)
    enemies = list(enemy_positions)
    best_cell = safe_center
    best_score = -1e9
    for cell, d_center in dist_map.items():
        if cell in danger_cells:
            continue
        deg = nav.degree.get(cell, 1)
        cx, cy = nav.center_of(cell)
        score = 1.6 * deg - 0.85 * d_center
        if enemies:
            min_ed = min(math.hypot(cx - ex, cy - ey) for ex, ey in enemies)
            # Prefer medium engagement distance (~2.2 cells): not point-blank, not isolated corner
            ideal = nav.cell_size * 2.2
            score -= abs(min_ed - ideal) / (nav.cell_size * 1.4)
        if score > best_score:
            best_score = score
            best_cell = cell
    return best_cell

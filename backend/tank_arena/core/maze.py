from __future__ import annotations

from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math

import numpy as np

from tank_arena.core.config import MazeConfig
from tank_arena.core.types import WallSegment

MAZE_PRESETS: dict[str, tuple[int, int]] = {
    "small": (10, 7),
    "medium": (13, 9),
    "large": (16, 11),
}

Cell = tuple[int, int]
Edge = tuple[Cell, Cell]


@dataclass(frozen=True)
class MazeData:
    cols: int
    rows: int
    cell_size: float
    width: float
    height: float
    walls: tuple[WallSegment, ...]
    adj: dict[Cell, tuple[Cell, ...]]
    safe_center: Cell
    bfs_dist: dict[Cell, int]
    max_bfs_dist: int

    @property
    def outer_walls(self) -> list[WallSegment]:
        return [w for w in self.walls if not w.is_inner]

    @property
    def inner_walls(self) -> list[WallSegment]:
        return [w for w in self.walls if w.is_inner]

    def cell_center(self, col: int, row: int) -> tuple[float, float]:
        return ((col + 0.5) * self.cell_size, (row + 0.5) * self.cell_size)

    def world_to_cell(self, x: float, y: float) -> Cell:
        col = max(0, min(self.cols - 1, int(x // self.cell_size)))
        row = max(0, min(self.rows - 1, int(y // self.cell_size)))
        return (col, row)


def resolve_maze_dimensions(config: MazeConfig) -> tuple[int, int]:
    return (config.cols, config.rows)


def bfs_distances(
    adj: Mapping[Cell, Sequence[Cell]],
    start: Cell,
) -> dict[Cell, int]:
    dist: dict[Cell, int] = {start: 0}
    queue: deque[Cell] = deque([start])
    while queue:
        cur = queue.popleft()
        cur_d = dist[cur]
        for nxt in adj.get(cur, ()):
            if nxt not in dist:
                dist[nxt] = cur_d + 1
                queue.append(nxt)
    return dist


def generate_maze(
    cols: int,
    rows: int,
    loop_ratio: float = 0.28,
    cell_size: float = 100.0,
    seed: int = 0,
    rng: np.random.Generator | None = None,
) -> MazeData:
    if cols < 2 or rows < 2:
        raise ValueError(f"Maze dimensions must be >= 2x2, got {cols}x{rows}")
    if not math.isfinite(cell_size) or cell_size <= 0.0:
        raise ValueError(f"cell_size must be finite and > 0, got {cell_size}")

    ratio = float(loop_ratio)
    if not math.isfinite(ratio):
        raise ValueError(f"loop_ratio must be finite, got {loop_ratio}")
    clamped_ratio = max(0.0, min(1.0, ratio))
    gen = rng if rng is not None else np.random.default_rng(seed)

    start_cell: Cell = (int(gen.integers(0, cols)), int(gen.integers(0, rows)))
    visited: set[Cell] = {start_cell}
    stack: list[Cell] = [start_cell]
    open_edges: set[Edge] = set()

    while stack:
        c, r = stack[-1]
        candidates = [(c, r - 1), (c + 1, r), (c, r + 1), (c - 1, r)]
        neighbors = [
            (nc, nr)
            for nc, nr in candidates
            if 0 <= nc < cols and 0 <= nr < rows and (nc, nr) not in visited
        ]
        if neighbors:
            nxt = neighbors[int(gen.integers(0, len(neighbors)))]
            visited.add(nxt)
            cur = (c, r)
            edge: Edge = (cur, nxt) if cur <= nxt else (nxt, cur)
            open_edges.add(edge)
            stack.append(nxt)
        else:
            stack.pop()

    all_internal_edges: list[Edge] = []
    for r in range(rows):
        for c in range(cols - 1):
            all_internal_edges.append(((c, r), (c + 1, r)))
    for r in range(rows - 1):
        for c in range(cols):
            all_internal_edges.append(((c, r), (c, r + 1)))

    closed_edges = [e for e in all_internal_edges if e not in open_edges]
    remove_count = round(len(closed_edges) * clamped_ratio)
    if remove_count > 0:
        perm = gen.permutation(len(closed_edges))
        for idx in perm[:remove_count]:
            open_edges.add(closed_edges[int(idx)])
        remaining_indices = sorted(int(idx) for idx in perm[remove_count:])
        remaining_edges = [closed_edges[idx] for idx in remaining_indices]
    else:
        remaining_edges = closed_edges

    width = cols * cell_size
    height = rows * cell_size

    walls: list[WallSegment] = [
        WallSegment(x1=0.0, y1=0.0, x2=width, y2=0.0, is_inner=False, wall_type="solid"),
        WallSegment(x1=width, y1=0.0, x2=width, y2=height, is_inner=False, wall_type="solid"),
        WallSegment(x1=0.0, y1=height, x2=width, y2=height, is_inner=False, wall_type="solid"),
        WallSegment(x1=0.0, y1=0.0, x2=0.0, y2=height, is_inner=False, wall_type="solid"),
    ]

    for (c1, r1), (c2, r2) in remaining_edges:
        if r1 == r2:
            # Horizontal neighbors separated by a vertical wall segment
            wx = (c1 + 1) * cell_size
            walls.append(
                WallSegment(
                    x1=wx,
                    y1=r1 * cell_size,
                    x2=wx,
                    y2=(r1 + 1) * cell_size,
                    is_inner=True,
                    wall_type="solid",
                )
            )
        else:
            # Vertical neighbors separated by a horizontal wall segment
            wy = (r1 + 1) * cell_size
            walls.append(
                WallSegment(
                    x1=c1 * cell_size,
                    y1=wy,
                    x2=(c1 + 1) * cell_size,
                    y2=wy,
                    is_inner=True,
                    wall_type="solid",
                )
            )

    adj_lists: dict[Cell, list[Cell]] = {
        (c, r): [] for r in range(rows) for c in range(cols)
    }
    for u, v in sorted(open_edges):
        adj_lists[u].append(v)
        adj_lists[v].append(u)

    adj: dict[Cell, tuple[Cell, ...]] = {
        cell: tuple(sorted(neighbors)) for cell, neighbors in adj_lists.items()
    }

    safe_center: Cell = (cols // 2, rows // 2)
    dist_map = bfs_distances(adj, safe_center)
    max_dist = max(dist_map.values()) if dist_map else 0

    return MazeData(
        cols=cols,
        rows=rows,
        cell_size=cell_size,
        width=width,
        height=height,
        walls=tuple(walls),
        adj=adj,
        safe_center=safe_center,
        bfs_dist=dist_map,
        max_bfs_dist=max_dist,
    )


def generate_maze_from_config(
    config: MazeConfig,
    cell_size: float = 100.0,
    seed: int = 0,
    rng: np.random.Generator | None = None,
) -> MazeData:
    cols, rows = resolve_maze_dimensions(config)
    return generate_maze(
        cols=cols,
        rows=rows,
        loop_ratio=config.loop_ratio,
        cell_size=cell_size,
        seed=seed,
        rng=rng,
    )

# ==============================================================================
# PLATFORM-PROVIDED FILE — DO NOT EDIT MANUALLY
# 1:1 mirror of Tank Arena's deterministic physics & collision engine.
# ==============================================================================
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
import math
from typing import Protocol

EPS = 1e-9
U_EPS = 1e-9
T_TIE_EPS = 1e-6
RAY_NUDGE = 1e-4


class WallLike(Protocol):
    """Structural interface satisfied by both core WallSegment and SDK WallView."""

    @property
    def x1(self) -> float: ...
    @property
    def y1(self) -> float: ...
    @property
    def x2(self) -> float: ...
    @property
    def y2(self) -> float: ...


@dataclass(frozen=True)
class CircleTarget:
    target_id: str
    x: float
    y: float
    radius: float


@dataclass(frozen=True)
class BulletStepResult:
    x: float
    y: float
    vx: float
    vy: float
    bounces_left: int
    bounces_this_step: int
    hit_target_id: str | None
    hit_pos: tuple[float, float] | None
    destroyed_by_bounce_limit: bool
    path_points: tuple[tuple[float, float], ...]


@dataclass(frozen=True)
class MuzzleSpawnResult:
    x: float
    y: float
    vx: float
    vy: float
    bounces_left: int
    bounce_count: int
    hit_target_id: str | None
    hit_pos: tuple[float, float] | None
    destroyed: bool


@dataclass(frozen=True)
class LaserTargetHit:
    target_id: str
    segment_index: int
    x: float
    y: float
    distance_along_beam: float


@dataclass(frozen=True)
class LaserTraceResult:
    points: tuple[tuple[float, float], ...]
    hits: tuple[LaserTargetHit, ...]
    total_length: float
    bounces_used: int


def world_to_cell(
    x: float,
    y: float,
    cols: int,
    rows: int,
    cell_size: float,
) -> tuple[int, int]:
    """Exact world-to-grid cell mapping used for hazard checks and spawns."""
    col = max(0, min(int(cols) - 1, int(x // cell_size)))
    row = max(0, min(int(rows) - 1, int(y // cell_size)))
    return (col, row)


def cell_center(col: int, row: int, cell_size: float) -> tuple[float, float]:
    """Exact center world coordinates of grid cell (col, row)."""
    return ((col + 0.5) * cell_size, (row + 0.5) * cell_size)


def is_within_pickup_radius(
    tank_x: float,
    tank_y: float,
    pickup_x: float,
    pickup_y: float,
    pickup_radius: float = 24.0,
) -> bool:
    """Exact power-up pickup collision test."""
    return math.hypot(tank_x - pickup_x, tank_y - pickup_y) <= pickup_radius


def can_bullet_hit_target(
    target_id: str,
    owner_id: str,
    bounces_made: int,
    age: float,
    self_damage_enabled: bool = True,
    self_damage_grace: float = 0.15,
) -> bool:
    """Exact bullet hit eligibility rule (including self-damage grace & bounce rule)."""
    if target_id != owner_id:
        return True
    if not self_damage_enabled:
        return False
    return bounces_made > 0 or age >= self_damage_grace


def can_laser_hit_target(
    target_id: str,
    shooter_id: str,
    segment_index: int,
    self_damage_enabled: bool = True,
) -> bool:
    """Exact laser hit eligibility rule (segment 0 never self-damages)."""
    if target_id != shooter_id:
        return True
    return segment_index > 0 and self_damage_enabled


def closest_point_on_segment(
    px: float,
    py: float,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
) -> tuple[float, float]:
    abx = x2 - x1
    aby = y2 - y1
    ab_len_sq = abx * abx + aby * aby
    if ab_len_sq <= EPS:
        return (x1, y1)
    s = max(0.0, min(1.0, ((px - x1) * abx + (py - y1) * aby) / ab_len_sq))
    return (x1 + s * abx, y1 + s * aby)


def resolve_circle_walls(
    x: float,
    y: float,
    prev_x: float,
    prev_y: float,
    radius: float,
    walls: Sequence[WallLike],
    arena_width: float,
    arena_height: float,
    passes: int = 3,
    obstacles: Sequence[CircleTarget] = (),
) -> tuple[float, float]:
    """Resolve circle collisions against static circular obstacles (other tanks), walls, and arena bounds.

    Static obstacles are never moved (a moving tank cannot push other tanks).
    """
    nx, ny = float(x), float(y)
    r_sq = radius * radius

    for _ in range(max(1, passes)):
        for obs in obstacles:
            min_dist = radius + obs.radius
            dx = nx - obs.x
            dy = ny - obs.y
            dist_sq = dx * dx + dy * dy
            if dist_sq < min_dist * min_dist:
                if dist_sq > EPS * EPS:
                    dist = math.sqrt(dist_sq)
                    push = min_dist - dist
                    nx += (dx / dist) * push
                    ny += (dy / dist) * push
                else:
                    pdx = prev_x - obs.x
                    pdy = prev_y - obs.y
                    pdist = math.hypot(pdx, pdy)
                    if pdist > EPS:
                        nx = obs.x + (pdx / pdist) * min_dist
                        ny = obs.y + (pdy / pdist) * min_dist
                    else:
                        nx = obs.x + min_dist
                        ny = obs.y

        for w in walls:
            cx, cy = closest_point_on_segment(nx, ny, w.x1, w.y1, w.x2, w.y2)
            dx = nx - cx
            dy = ny - cy
            dist_sq = dx * dx + dy * dy
            if dist_sq < r_sq:
                if dist_sq > EPS * EPS:
                    dist = math.sqrt(dist_sq)
                    push = radius - dist
                    nx += (dx / dist) * push
                    ny += (dy / dist) * push
                else:
                    abx = w.x2 - w.x1
                    aby = w.y2 - w.y1
                    ab_len = math.hypot(abx, aby)
                    if ab_len > EPS:
                        unx, uny = -aby / ab_len, abx / ab_len
                    else:
                        unx, uny = 1.0, 0.0
                    if (prev_x - cx) * unx + (prev_y - cy) * uny < -EPS:
                        unx, uny = -unx, -uny
                    nx = cx + unx * radius
                    ny = cy + uny * radius

        nx = max(radius, min(arena_width - radius, nx))
        ny = max(radius, min(arena_height - radius, ny))

    # Wedge guard: prevent squeezing into an obstacle when pinned against walls/other tanks.
    if obstacles:
        for obs in obstacles:
            min_dist = radius + obs.radius
            thresh = max(0.0, min_dist - 1e-4)
            new_dist_sq = (nx - obs.x) ** 2 + (ny - obs.y) ** 2
            if new_dist_sq < thresh * thresh:
                prev_dist_sq = (prev_x - obs.x) ** 2 + (prev_y - obs.y) ** 2
                if prev_dist_sq >= thresh * thresh or new_dist_sq < prev_dist_sq:
                    return (float(prev_x), float(prev_y))

    return (nx, ny)


resolve_circle_obstacles = resolve_circle_walls


def advance_tank_speed(
    current_speed: float,
    move: int,
    forward_speed: float = 150.0,
    backward_speed: float = 100.0,
    acceleration: float = 900.0,
    deceleration: float = 1100.0,
    dt: float = 1.0 / 60.0,
) -> float:
    """Advance signed tank linear speed along its heading with acceleration/deceleration inertia."""
    move_i = max(-1, min(1, int(move)))
    target = forward_speed if move_i > 0 else (-backward_speed if move_i < 0 else 0.0)
    if acceleration <= 0.0 or deceleration <= 0.0 or dt <= 0.0:
        return target

    v = float(current_speed)
    if target == 0.0:
        dv = deceleration * dt
        if abs(v) <= dv:
            return 0.0
        return v - math.copysign(dv, v)

    if v == 0.0 or (v * target) > 0.0:
        rate = acceleration if abs(target) > abs(v) else deceleration
        delta = target - v
        step = rate * dt
        if abs(delta) <= step:
            return target
        return v + math.copysign(step, delta)

    # Reversing direction: brake to 0 using deceleration, then accelerate with remaining dt
    t_zero = abs(v) / deceleration
    if dt <= t_zero:
        return v - math.copysign(deceleration * dt, v)
    rem_dt = dt - t_zero
    accel_step = acceleration * rem_dt
    if accel_step >= abs(target):
        return target
    return math.copysign(accel_step, target)


def step_tank_kinematics_inertial(
    x: float,
    y: float,
    angle: float,
    current_speed: float,
    move: int,
    turn: int,
    walls: Sequence[WallLike],
    arena_width: float,
    arena_height: float,
    dt: float,
    tank_radius: float = 14.0,
    forward_speed: float = 150.0,
    backward_speed: float = 100.0,
    acceleration: float = 900.0,
    deceleration: float = 1100.0,
    turn_speed: float = 3.4,
    relaxation_passes: int = 3,
    obstacles: Sequence[CircleTarget] = (),
) -> tuple[float, float, float, float]:
    """Advance tank pose and linear speed by one step with inertia and wall sliding."""
    move_i = max(-1, min(1, int(move)))
    turn_i = max(-1, min(1, int(turn)))
    new_angle = (angle + turn_i * turn_speed * dt) % math.tau
    new_speed = advance_tank_speed(
        current_speed=current_speed,
        move=move_i,
        forward_speed=forward_speed,
        backward_speed=backward_speed,
        acceleration=acceleration,
        deceleration=deceleration,
        dt=dt,
    )
    ux = math.cos(new_angle)
    uy = math.sin(new_angle)
    cand_x = x + ux * new_speed * dt
    cand_y = y + uy * new_speed * dt
    fx, fy = resolve_circle_walls(
        cand_x,
        cand_y,
        x,
        y,
        tank_radius,
        walls,
        arena_width,
        arena_height,
        passes=relaxation_passes,
        obstacles=obstacles,
    )
    if dt > EPS:
        achieved = ((fx - x) * ux + (fy - y) * uy) / dt
        if new_speed >= 0.0:
            actual_speed = max(0.0, min(new_speed, achieved))
        else:
            actual_speed = min(0.0, max(new_speed, achieved))
    else:
        actual_speed = new_speed
    return (fx, fy, new_angle, actual_speed)


def step_tank_kinematics(
    x: float,
    y: float,
    angle: float,
    move: int,
    turn: int,
    walls: Sequence[WallLike],
    arena_width: float,
    arena_height: float,
    dt: float,
    tank_radius: float = 14.0,
    forward_speed: float = 150.0,
    backward_speed: float = 100.0,
    turn_speed: float = 3.4,
    relaxation_passes: int = 3,
    obstacles: Sequence[CircleTarget] = (),
) -> tuple[float, float, float]:
    """Advance tank pose by one step with wall sliding and non-pushing tank-to-tank collision."""
    move_i = max(-1, min(1, int(move)))
    turn_i = max(-1, min(1, int(turn)))
    new_angle = (angle + turn_i * turn_speed * dt) % math.tau
    speed = forward_speed if move_i > 0 else (-backward_speed if move_i < 0 else 0.0)
    cand_x = x + math.cos(new_angle) * speed * dt
    cand_y = y + math.sin(new_angle) * speed * dt
    fx, fy = resolve_circle_walls(
        cand_x,
        cand_y,
        x,
        y,
        tank_radius,
        walls,
        arena_width,
        arena_height,
        passes=relaxation_passes,
        obstacles=obstacles,
    )
    return (fx, fy, new_angle)


def segment_intersection(
    ax: float,
    ay: float,
    dx: float,
    dy: float,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    t_min: float = 0.0,
) -> tuple[float, float] | None:
    wx = x2 - x1
    wy = y2 - y1
    denom = dx * wy - dy * wx
    if abs(denom) <= EPS:
        return None
    qpx = x1 - ax
    qpy = y1 - ay
    t = (qpx * wy - qpy * wx) / denom
    u = (qpx * dy - qpy * dx) / denom
    if (t_min - EPS) <= t <= (1.0 + EPS) and (-U_EPS) <= u <= (1.0 + U_EPS):
        return (max(0.0, min(1.0, t)), max(0.0, min(1.0, u)))
    return None


def segment_circle_intersection(
    ax: float,
    ay: float,
    dx: float,
    dy: float,
    cx: float,
    cy: float,
    radius: float,
) -> float | None:
    fx = ax - cx
    fy = ay - cy
    a = dx * dx + dy * dy
    c = fx * fx + fy * fy - radius * radius
    if c <= 0.0:
        return 0.0
    if a <= EPS:
        return None
    b = 2.0 * (fx * dx + fy * dy)
    disc = b * b - 4.0 * a * c
    if disc < 0.0:
        return None
    t = (-b - math.sqrt(disc)) / (2.0 * a)
    if 0.0 <= t <= 1.0:
        return t
    return None


def _segment_blocked_by_wall(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    walls: Sequence[WallLike],
) -> bool:
    dx = x2 - x1
    dy = y2 - y1
    if dx * dx + dy * dy <= EPS * EPS:
        return False
    for w in walls:
        hit = segment_intersection(x1, y1, dx, dy, w.x1, w.y1, w.x2, w.y2, t_min=0.0)
        if hit is not None:
            t_hit, _ = hit
            if 0.0 <= t_hit < 1.0 - EPS:
                return True
    return False


def _wall_outward_normal(w: WallLike, vx: float, vy: float) -> tuple[float, float] | None:
    wx = w.x2 - w.x1
    wy = w.y2 - w.y1
    w_len = math.hypot(wx, wy)
    if w_len <= EPS:
        return None
    nx, ny = -wy / w_len, wx / w_len
    if vx * nx + vy * ny > 0.0:
        nx, ny = -nx, -ny
    return (nx, ny)


def _find_flat_barrier_for_wall(
    w_cand: WallLike,
    hx: float,
    hy: float,
    vx: float,
    vy: float,
    walls: Sequence[WallLike],
) -> tuple[tuple[float, float], tuple[float, float]] | None:
    wx = w_cand.x2 - w_cand.x1
    wy = w_cand.y2 - w_cand.y1
    w_len = math.hypot(wx, wy)
    if w_len <= EPS:
        return None
    tx, ty = wx / w_len, wy / w_len
    normal = _wall_outward_normal(w_cand, vx, vy)
    if normal is None:
        return None
    nfx, nfy = normal
    if vx * nfx + vy * nfy >= 0.0:
        return None

    s_hit = (hx - w_cand.x1) * tx + (hy - w_cand.y1) * ty
    px = w_cand.x1 + s_hit * tx
    py = w_cand.y1 + s_hit * ty

    collinear_tol = 1e-6
    intervals: list[tuple[float, float]] = []
    for w in walls:
        lx = w.x2 - w.x1
        ly = w.y2 - w.y1
        if lx * lx + ly * ly <= EPS * EPS:
            continue
        d1 = abs((w.x1 - px) * nfx + (w.y1 - py) * nfy)
        d2 = abs((w.x2 - px) * nfx + (w.y2 - py) * nfy)
        if d1 <= collinear_tol and d2 <= collinear_tol:
            s1 = (w.x1 - px) * tx + (w.y1 - py) * ty
            s2 = (w.x2 - px) * tx + (w.y2 - py) * ty
            intervals.append((min(s1, s2), max(s1, s2)))

    cov_min: float | None = None
    cov_max: float | None = None
    for s_min, s_max in intervals:
        if s_min <= collinear_tol and s_max >= -collinear_tol:
            cov_min = s_min if cov_min is None else min(cov_min, s_min)
            cov_max = s_max if cov_max is None else max(cov_max, s_max)
    if cov_min is None or cov_max is None:
        return None

    changed = True
    while changed:
        changed = False
        for s_min, s_max in intervals:
            if s_min <= cov_max + collinear_tol and s_max >= cov_min - collinear_tol:
                new_min = min(cov_min, s_min)
                new_max = max(cov_max, s_max)
                if new_min < cov_min - EPS or new_max > cov_max + EPS:
                    cov_min, cov_max = new_min, new_max
                    changed = True

    if cov_min < -EPS and cov_max > EPS:
        return ((px, py), (nfx, nfy))
    return None


def _find_earliest_wall_hits(
    ox: float,
    oy: float,
    dx: float,
    dy: float,
    vx: float,
    vy: float,
    walls: Sequence[WallLike],
    last_hit_wall_indices: set[int],
) -> tuple[
    float,
    tuple[float, float],
    set[int],
    float,
    float,
    tuple[float, float],
] | None:
    hits: list[tuple[float, int, WallLike]] = []
    for idx, w in enumerate(walls):
        t_min = 1e-6 if idx in last_hit_wall_indices else 0.0
        res = segment_intersection(ox, oy, dx, dy, w.x1, w.y1, w.x2, w.y2, t_min=t_min)
        if res is not None:
            t_hit, _ = res
            hits.append((t_hit, idx, w))

    if not hits:
        return None

    min_t = min(t for t, _, _ in hits)
    tied = [(idx, w) for t, idx, w in hits if t - min_t <= T_TIE_EPS]
    hx = ox + min_t * dx
    hy = oy + min_t * dy

    if len(tied) > 1:
        barriers: list[tuple[tuple[float, float], tuple[float, float]]] = []
        for _, w in tied:
            barrier = _find_flat_barrier_for_wall(w, hx, hy, vx, vy, walls)
            if barrier is not None:
                barriers.append(barrier)
        if barriers:
            filtered_tied: list[tuple[int, WallLike]] = []
            for idx, w in tied:
                occluded = False
                for (bpx, bpy), (bnx, bny) in barriers:
                    d1 = (w.x1 - bpx) * bnx + (w.y1 - bpy) * bny
                    d2 = (w.x2 - bpx) * bnx + (w.y2 - bpy) * bny
                    if min(d1, d2) < -EPS and max(d1, d2) <= EPS:
                        occluded = True
                        break
                if not occluded:
                    filtered_tied.append((idx, w))
            if filtered_tied:
                tied = filtered_tied

    unique_normals: list[tuple[float, float]] = []
    for _, w in tied:
        normal = _wall_outward_normal(w, vx, vy)
        if normal is None:
            continue
        nx, ny = normal
        if not any(nx * ux + ny * uy > 1.0 - 1e-5 for ux, uy in unique_normals):
            unique_normals.append((nx, ny))

    nvx, nvy = vx, vy
    for nx, ny in unique_normals:
        dot = nvx * nx + nvy * ny
        if dot < 0.0:
            nvx -= 2.0 * dot * nx
            nvy -= 2.0 * dot * ny

    px_n = sum(nx for nx, _ in unique_normals)
    py_n = sum(ny for _, ny in unique_normals)
    p_len = math.hypot(px_n, py_n)
    if p_len > EPS:
        pnx, pny = px_n / p_len, py_n / p_len
    else:
        v_len = math.hypot(nvx, nvy)
        if v_len > EPS:
            pnx, pny = nvx / v_len, nvy / v_len
        else:
            pnx, pny = 0.0, 0.0

    tied_indices = {idx for idx, _ in tied}
    return (min_t, (hx, hy), tied_indices, nvx, nvy, (pnx, pny))


def _find_earliest_target_hit(
    ox: float,
    oy: float,
    dx: float,
    dy: float,
    targets: Sequence[CircleTarget],
    walls: Sequence[WallLike],
    extra_radius: float,
    bounces_so_far: int,
    elapsed_in_step: float,
    target_filter: Callable[[str, int, float], bool] | None,
    substep_dt: float = 0.0,
) -> tuple[float, str, tuple[float, float]] | None:
    best_t: float | None = None
    best_id: str | None = None
    best_pos: tuple[float, float] | None = None

    for target in targets:
        hit_radius = target.radius + extra_radius
        t_hit = segment_circle_intersection(ox, oy, dx, dy, target.x, target.y, hit_radius)
        if t_hit is None:
            continue
        hit_time = elapsed_in_step + t_hit * substep_dt
        if target_filter is not None and not target_filter(
            target.target_id, bounces_so_far, hit_time
        ):
            continue
        hx = ox + t_hit * dx
        hy = oy + t_hit * dy
        if _segment_blocked_by_wall(hx, hy, target.x, target.y, walls):
            continue
        if best_t is None or t_hit < best_t or (
            abs(t_hit - best_t) <= EPS and best_id is not None and target.target_id < best_id
        ):
            best_t = t_hit
            best_id = target.target_id
            best_pos = (hx, hy)

    if best_t is None or best_id is None or best_pos is None:
        return None
    return (best_t, best_id, best_pos)


def step_bullet_ccd(
    x: float,
    y: float,
    vx: float,
    vy: float,
    bounces_left: int,
    walls: Sequence[WallLike],
    dt: float,
    targets: Sequence[CircleTarget] = (),
    bullet_radius: float = 4.0,
    max_substeps: int = 8,
    target_filter: Callable[[str, int, float], bool] | None = None,
) -> BulletStepResult:
    cx, cy = float(x), float(y)
    cvx, cvy = float(vx), float(vy)
    rem_bounces = int(bounces_left)
    bounces_this_step = 0
    rem_dt = max(0.0, float(dt))
    path_points: list[tuple[float, float]] = [(cx, cy)]
    last_hit_walls: set[int] = set()

    for _ in range(max(1, max_substeps)):
        if rem_dt <= EPS:
            break
        dx = cvx * rem_dt
        dy = cvy * rem_dt

        wall_hit = _find_earliest_wall_hits(
            cx, cy, dx, dy, cvx, cvy, walls, last_hit_walls
        )
        t_wall = wall_hit[0] if wall_hit is not None else None

        target_hit = _find_earliest_target_hit(
            cx,
            cy,
            dx,
            dy,
            targets,
            walls,
            extra_radius=bullet_radius,
            bounces_so_far=bounces_this_step,
            elapsed_in_step=dt - rem_dt,
            target_filter=target_filter,
            substep_dt=rem_dt,
        )

        wall_limit = t_wall if t_wall is not None else 1.0
        if target_hit is not None and target_hit[0] <= wall_limit:
            _, hit_id, hit_pos = target_hit
            path_points.append(hit_pos)
            return BulletStepResult(
                x=hit_pos[0],
                y=hit_pos[1],
                vx=cvx,
                vy=cvy,
                bounces_left=rem_bounces,
                bounces_this_step=bounces_this_step,
                hit_target_id=hit_id,
                hit_pos=hit_pos,
                destroyed_by_bounce_limit=False,
                path_points=tuple(path_points),
            )

        if wall_hit is not None:
            t_w, hit_pos, tied_indices, nvx, nvy, (pnx, pny) = wall_hit
            path_points.append(hit_pos)
            if rem_bounces <= 0:
                return BulletStepResult(
                    x=hit_pos[0],
                    y=hit_pos[1],
                    vx=cvx,
                    vy=cvy,
                    bounces_left=0,
                    bounces_this_step=bounces_this_step,
                    hit_target_id=None,
                    hit_pos=hit_pos,
                    destroyed_by_bounce_limit=True,
                    path_points=tuple(path_points),
                )
            rem_bounces -= 1
            bounces_this_step += 1
            cvx, cvy = nvx, nvy
            cx = hit_pos[0] + pnx * RAY_NUDGE
            cy = hit_pos[1] + pny * RAY_NUDGE
            last_hit_walls = tied_indices
            rem_dt *= max(0.0, 1.0 - t_w)
        else:
            cx += dx
            cy += dy
            path_points.append((cx, cy))
            rem_dt = 0.0
            break

    return BulletStepResult(
        x=cx,
        y=cy,
        vx=cvx,
        vy=cvy,
        bounces_left=rem_bounces,
        bounces_this_step=bounces_this_step,
        hit_target_id=None,
        hit_pos=None,
        destroyed_by_bounce_limit=False,
        path_points=tuple(path_points),
    )


def trace_muzzle_spawn(
    tank_x: float,
    tank_y: float,
    angle: float,
    barrel_length: float,
    bullet_speed: float,
    max_bounces: int,
    walls: Sequence[WallLike],
    targets: Sequence[CircleTarget] = (),
    bullet_radius: float = 4.0,
    max_substeps: int = 8,
) -> MuzzleSpawnResult:
    cx, cy = float(tank_x), float(tank_y)
    ux, uy = math.cos(angle), math.sin(angle)
    rem_dist = max(0.0, float(barrel_length))
    bounce_count = 0
    rem_bounces = int(max_bounces)
    last_hit_walls: set[int] = set()

    for _ in range(max(1, max_substeps)):
        if rem_dist <= EPS:
            break
        dx = ux * rem_dist
        dy = uy * rem_dist

        wall_hit = _find_earliest_wall_hits(
            cx, cy, dx, dy, ux, uy, walls, last_hit_walls
        )
        t_wall = wall_hit[0] if wall_hit is not None else None

        target_hit = _find_earliest_target_hit(
            cx,
            cy,
            dx,
            dy,
            targets,
            walls,
            extra_radius=bullet_radius,
            bounces_so_far=bounce_count,
            elapsed_in_step=0.0,
            target_filter=None,
        )

        wall_limit = t_wall if t_wall is not None else 1.0
        if target_hit is not None and target_hit[0] <= wall_limit:
            _, hit_id, hit_pos = target_hit
            return MuzzleSpawnResult(
                x=hit_pos[0],
                y=hit_pos[1],
                vx=ux * bullet_speed,
                vy=uy * bullet_speed,
                bounces_left=rem_bounces,
                bounce_count=bounce_count,
                hit_target_id=hit_id,
                hit_pos=hit_pos,
                destroyed=False,
            )

        if wall_hit is not None:
            t_w, hit_pos, tied_indices, nux, nuy, (pnx, pny) = wall_hit
            if rem_bounces <= 0:
                return MuzzleSpawnResult(
                    x=hit_pos[0],
                    y=hit_pos[1],
                    vx=ux * bullet_speed,
                    vy=uy * bullet_speed,
                    bounces_left=0,
                    bounce_count=bounce_count,
                    hit_target_id=None,
                    hit_pos=hit_pos,
                    destroyed=True,
                )
            rem_bounces -= 1
            bounce_count += 1
            u_len = math.hypot(nux, nuy)
            if u_len > EPS:
                ux, uy = nux / u_len, nuy / u_len
            cx = hit_pos[0] + pnx * RAY_NUDGE
            cy = hit_pos[1] + pny * RAY_NUDGE
            last_hit_walls = tied_indices
            rem_dist *= max(0.0, 1.0 - t_w)
        else:
            cx += dx
            cy += dy
            rem_dist = 0.0
            break

    return MuzzleSpawnResult(
        x=cx,
        y=cy,
        vx=ux * bullet_speed,
        vy=uy * bullet_speed,
        bounces_left=rem_bounces,
        bounce_count=bounce_count,
        hit_target_id=None,
        hit_pos=None,
        destroyed=False,
    )


def trace_laser_beam(
    origin_x: float,
    origin_y: float,
    angle: float,
    walls: Sequence[WallLike],
    targets: Sequence[CircleTarget] = (),
    max_length: float = 1200.0,
    max_bounces: int = 5,
    max_substeps_extra: int = 0,
) -> LaserTraceResult:
    ox, oy = float(origin_x), float(origin_y)
    ux, uy = math.cos(angle), math.sin(angle)
    rem_len = max(0.0, float(max_length))
    traveled = 0.0
    bounces_used = 0
    points: list[tuple[float, float]] = [(ox, oy)]
    all_hits: list[LaserTargetHit] = []
    last_hit_walls: set[int] = set()

    total_segments = max(1, int(max_bounces) + 1 + max(0, int(max_substeps_extra)))
    for seg_idx in range(total_segments):
        if rem_len <= EPS:
            break
        dx = ux * rem_len
        dy = uy * rem_len

        wall_hit = _find_earliest_wall_hits(
            ox, oy, dx, dy, ux, uy, walls, last_hit_walls
        )
        t_wall = wall_hit[0] if wall_hit is not None else None
        seg_t_end = t_wall if t_wall is not None else 1.0
        seg_len = seg_t_end * rem_len
        if wall_hit is not None:
            end_x, end_y = wall_hit[1]
        else:
            end_x, end_y = ox + dx, oy + dy

        seg_hits: list[LaserTargetHit] = []
        for target in targets:
            t_hit = segment_circle_intersection(ox, oy, dx, dy, target.x, target.y, target.radius)
            max_target_t = (seg_t_end - EPS) if t_wall is not None else (1.0 + EPS)
            if t_hit is not None and t_hit <= max_target_t:
                hx = ox + t_hit * dx
                hy = oy + t_hit * dy
                if _segment_blocked_by_wall(hx, hy, target.x, target.y, walls):
                    continue
                seg_hits.append(
                    LaserTargetHit(
                        target_id=target.target_id,
                        segment_index=seg_idx,
                        x=hx,
                        y=hy,
                        distance_along_beam=traveled + t_hit * rem_len,
                    )
                )

        seg_hits.sort(key=lambda h: (h.distance_along_beam, h.target_id))
        all_hits.extend(seg_hits)

        points.append((end_x, end_y))
        traveled += seg_len
        rem_len = max(0.0, rem_len - seg_len)

        if wall_hit is None or bounces_used >= max_bounces or rem_len <= EPS:
            break

        _, _, tied_indices, nux, nuy, (pnx, pny) = wall_hit
        u_len = math.hypot(nux, nuy)
        if u_len > EPS:
            ux, uy = nux / u_len, nuy / u_len
        ox = end_x + pnx * RAY_NUDGE
        oy = end_y + pny * RAY_NUDGE
        last_hit_walls = tied_indices
        bounces_used += 1

    return LaserTraceResult(
        points=tuple(points),
        hits=tuple(all_hits),
        total_length=traveled,
        bounces_used=bounces_used,
    )

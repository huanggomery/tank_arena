from __future__ import annotations

"""Deterministic 2D physics & collision façade backed by the native C++17 kernel.

Single source of truth for both the official SimulationEngine and contestant
prediction APIs (`tank_arena_sdk.physics` / `arena_physics.py`).
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

try:
    from . import _physics_cpp as _native
except ImportError as exc:  # pragma: no cover - surfaced only when extension is unbuilt
    raise ImportError(
        "Native C++ physics extension 'tank_arena.sdk._physics_cpp' is not built. "
        "Run `uv run python setup.py build_ext --inplace` (or `uv sync`) from the repository root."
    ) from exc

EPS = 1e-9
U_EPS = 1e-9
T_TIE_EPS = 1e-6
RAY_NUDGE = 1e-4

CompiledWalls = _native.CompiledWalls
WallsInput = Sequence["WallLike"] | CompiledWalls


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


_native._register_result_types(
    BulletStepResult,
    MuzzleSpawnResult,
    LaserTargetHit,
    LaserTraceResult,
)


def compile_walls(walls: WallsInput) -> CompiledWalls:
    """Pre-compile wall segments into an opaque native buffer for zero-copy physics queries."""
    return _native.compile_walls(walls)


def world_to_cell(
    x: float,
    y: float,
    cols: int,
    rows: int,
    cell_size: float,
) -> tuple[int, int]:
    """Exact world-to-grid cell mapping used for hazard checks and spawns."""
    return _native.world_to_cell(x, y, cols, rows, cell_size)


def cell_center(col: int, row: int, cell_size: float) -> tuple[float, float]:
    """Exact center world coordinates of grid cell (col, row)."""
    return _native.cell_center(col, row, cell_size)


def is_within_pickup_radius(
    tank_x: float,
    tank_y: float,
    pickup_x: float,
    pickup_y: float,
    pickup_radius: float = 24.0,
) -> bool:
    """Exact power-up pickup collision test."""
    return _native.is_within_pickup_radius(tank_x, tank_y, pickup_x, pickup_y, pickup_radius)


def can_bullet_hit_target(
    target_id: str,
    owner_id: str,
    bounces_made: int,
    age: float,
    self_damage_enabled: bool = True,
    self_damage_grace: float = 0.15,
) -> bool:
    """Exact bullet hit eligibility rule (including self-damage grace & bounce rule)."""
    return _native.can_bullet_hit_target(
        target_id, owner_id, bounces_made, age, self_damage_enabled, self_damage_grace
    )


def can_laser_hit_target(
    target_id: str,
    shooter_id: str,
    segment_index: int,
    self_damage_enabled: bool = True,
) -> bool:
    """Exact laser hit eligibility rule (segment 0 never self-damages)."""
    return _native.can_laser_hit_target(
        target_id, shooter_id, segment_index, self_damage_enabled
    )


def closest_point_on_segment(
    px: float,
    py: float,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
) -> tuple[float, float]:
    """Return the closest point on segment (x1, y1)-(x2, y2) to point (px, py)."""
    return _native.closest_point_on_segment(px, py, x1, y1, x2, y2)


def resolve_circle_walls(
    x: float,
    y: float,
    prev_x: float,
    prev_y: float,
    radius: float,
    walls: WallsInput,
    arena_width: float,
    arena_height: float,
    passes: int = 3,
    obstacles: Sequence[CircleTarget] = (),
) -> tuple[float, float]:
    """Resolve circle collisions against static circular obstacles (other tanks), walls, and arena bounds.

    Static obstacles are never moved (a moving tank cannot push other tanks).
    """
    return _native.resolve_circle_walls(
        x, y, prev_x, prev_y, radius, walls, arena_width, arena_height, passes, obstacles
    )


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
    return _native.advance_tank_speed(
        current_speed, move, forward_speed, backward_speed, acceleration, deceleration, dt
    )


def step_tank_kinematics_inertial(
    x: float,
    y: float,
    angle: float,
    current_speed: float,
    move: int,
    turn: int,
    walls: WallsInput,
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
    return _native.step_tank_kinematics_inertial(
        x,
        y,
        angle,
        current_speed,
        move,
        turn,
        walls,
        arena_width,
        arena_height,
        dt,
        tank_radius,
        forward_speed,
        backward_speed,
        acceleration,
        deceleration,
        turn_speed,
        relaxation_passes,
        obstacles,
    )


def step_tank_kinematics(
    x: float,
    y: float,
    angle: float,
    move: int,
    turn: int,
    walls: WallsInput,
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
    return _native.step_tank_kinematics(
        x,
        y,
        angle,
        move,
        turn,
        walls,
        arena_width,
        arena_height,
        dt,
        tank_radius,
        forward_speed,
        backward_speed,
        turn_speed,
        relaxation_passes,
        obstacles,
    )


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
    """Return parametric intersection (t, u) of ray segment (a -> a+d) with (x1,y1)-(x2,y2), or None."""
    return _native.segment_intersection(ax, ay, dx, dy, x1, y1, x2, y2, t_min)


def segment_circle_intersection(
    ax: float,
    ay: float,
    dx: float,
    dy: float,
    cx: float,
    cy: float,
    radius: float,
) -> float | None:
    """Return earliest parametric t in [0, 1] where segment (a -> a+d) intersects circle, or None."""
    return _native.segment_circle_intersection(ax, ay, dx, dy, cx, cy, radius)


def segment_hits_any_wall(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    walls: WallsInput,
    eps: float = 1e-4,
) -> bool:
    """Return True if the open segment (x1, y1) -> (x2, y2) intersects any wall in `walls`."""
    return _native.segment_hits_any_wall(x1, y1, x2, y2, walls, eps)


def step_bullet_ccd(
    x: float,
    y: float,
    vx: float,
    vy: float,
    bounces_left: int,
    walls: WallsInput,
    dt: float,
    targets: Sequence[CircleTarget] = (),
    bullet_radius: float = 4.0,
    max_substeps: int = 8,
    target_filter: Callable[[str, int, float], bool] | None = None,
) -> BulletStepResult:
    """Advance a bullet over dt using multi-substep continuous collision detection and reflection."""
    return _native.step_bullet_ccd(
        x,
        y,
        vx,
        vy,
        bounces_left,
        walls,
        dt,
        targets,
        bullet_radius,
        max_substeps,
        target_filter,
    )


def trace_muzzle_spawn(
    tank_x: float,
    tank_y: float,
    angle: float,
    barrel_length: float,
    bullet_speed: float,
    max_bounces: int,
    walls: WallsInput,
    targets: Sequence[CircleTarget] = (),
    bullet_radius: float = 4.0,
    max_substeps: int = 8,
) -> MuzzleSpawnResult:
    """Trace bullet spawn along the gun barrel, including immediate wall bounce or close-range hit."""
    return _native.trace_muzzle_spawn(
        tank_x,
        tank_y,
        angle,
        barrel_length,
        bullet_speed,
        max_bounces,
        walls,
        targets,
        bullet_radius,
        max_substeps,
    )


def trace_laser_beam(
    origin_x: float,
    origin_y: float,
    angle: float,
    walls: WallsInput,
    targets: Sequence[CircleTarget] = (),
    max_length: float = 1200.0,
    max_bounces: int = 5,
    max_substeps_extra: int = 0,
) -> LaserTraceResult:
    """Trace a multi-bounce penetrating laser beam and return polyline points and ordered target hits."""
    return _native.trace_laser_beam(
        origin_x,
        origin_y,
        angle,
        walls,
        targets,
        max_length,
        max_bounces,
        max_substeps_extra,
    )


__all__ = [
    "EPS",
    "RAY_NUDGE",
    "T_TIE_EPS",
    "U_EPS",
    "BulletStepResult",
    "CircleTarget",
    "CompiledWalls",
    "LaserTargetHit",
    "LaserTraceResult",
    "MuzzleSpawnResult",
    "WallLike",
    "WallsInput",
    "advance_tank_speed",
    "can_bullet_hit_target",
    "can_laser_hit_target",
    "cell_center",
    "closest_point_on_segment",
    "compile_walls",
    "is_within_pickup_radius",
    "resolve_circle_obstacles",
    "resolve_circle_walls",
    "segment_circle_intersection",
    "segment_hits_any_wall",
    "segment_intersection",
    "step_bullet_ccd",
    "step_tank_kinematics",
    "step_tank_kinematics_inertial",
    "trace_laser_beam",
    "trace_muzzle_spawn",
    "world_to_cell",
]

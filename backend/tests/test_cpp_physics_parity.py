from __future__ import annotations

import math
import random

import pytest

from tank_arena.core.config import MatchConfig, MazeConfig, ParticipantConfig
from tank_arena.core.engine import SimulationEngine
from tank_arena.core.maze import generate_maze_from_config
from tank_arena.core.types import WallSegment
from tank_arena.sdk import _physics_cpp
from tank_arena_sdk import physics as sdk_physics


def test_compiled_walls_parity_across_all_operators() -> None:
    maze = generate_maze_from_config(MazeConfig(map_size="large"), seed=99)
    walls = maze.walls
    cwalls = sdk_physics.compile_walls(walls)
    assert len(cwalls) == len(walls)
    assert sdk_physics.compile_walls(cwalls) is cwalls

    rng = random.Random(2026)
    targets = [
        sdk_physics.CircleTarget(
            f"t{i}",
            rng.uniform(40.0, maze.width - 40.0),
            rng.uniform(40.0, maze.height - 40.0),
            14.0,
        )
        for i in range(6)
    ]

    for _ in range(30):
        x = rng.uniform(30.0, maze.width - 30.0)
        y = rng.uniform(30.0, maze.height - 30.0)
        ang = rng.uniform(0.0, math.tau)
        vx, vy = math.cos(ang) * 340.0, math.sin(ang) * 340.0

        b_seq = sdk_physics.step_bullet_ccd(x, y, vx, vy, 6, walls, 0.3, targets=targets)
        b_cmp = sdk_physics.step_bullet_ccd(x, y, vx, vy, 6, cwalls, 0.3, targets=targets)
        assert b_seq == b_cmp

        m_seq = sdk_physics.trace_muzzle_spawn(x, y, ang, 20.0, 340.0, 6, walls, targets=targets)
        m_cmp = sdk_physics.trace_muzzle_spawn(x, y, ang, 20.0, 340.0, 6, cwalls, targets=targets)
        assert m_seq == m_cmp

        l_seq = sdk_physics.trace_laser_beam(x, y, ang, walls, targets=targets, max_length=1200.0, max_bounces=5)
        l_cmp = sdk_physics.trace_laser_beam(x, y, ang, cwalls, targets=targets, max_length=1200.0, max_bounces=5)
        assert l_seq == l_cmp

        k_seq = sdk_physics.step_tank_kinematics_inertial(
            x, y, ang, 80.0, 1, -1, walls, maze.width, maze.height, 1.0 / 60.0, obstacles=targets
        )
        k_cmp = sdk_physics.step_tank_kinematics_inertial(
            x, y, ang, 80.0, 1, -1, cwalls, maze.width, maze.height, 1.0 / 60.0, obstacles=targets
        )
        assert k_seq == k_cmp


def test_step_bullet_ccd_target_filter_and_error_propagation() -> None:
    walls = [WallSegment(0.0, 0.0, 500.0, 0.0), WallSegment(0.0, 500.0, 500.0, 500.0)]
    targets = [sdk_physics.CircleTarget("owner", 100.0, 100.0, 14.0)]

    # Filter rejects owner on bounce 0
    res_skip = sdk_physics.step_bullet_ccd(
        60.0,
        100.0,
        340.0,
        0.0,
        6,
        walls,
        0.2,
        targets=targets,
        target_filter=lambda tid, bounces, elapsed: tid != "owner" or bounces > 0,
    )
    assert res_skip.hit_target_id is None

    # Filter error propagates cleanly out of C++
    def _boom(tid: str, bounces: int, elapsed: float) -> bool:
        raise ValueError("filter boom")

    with pytest.raises(ValueError, match="filter boom"):
        sdk_physics.step_bullet_ccd(
            60.0, 100.0, 340.0, 0.0, 6, walls, 0.2, targets=targets, target_filter=_boom
        )


def test_engine_compiled_walls_refreshes_on_wall_change() -> None:
    cfg = MatchConfig(
        participants=[ParticipantConfig(id="p0", name="p0"), ParticipantConfig(id="p1", name="p1")]
    )
    engine = SimulationEngine(cfg, seed=7)
    cw1 = engine.get_compiled_walls()
    assert cw1 is engine.get_compiled_walls()
    assert len(cw1) == len(engine.world.walls)

    # Simulate wall replacement (as in FINAL SHOWDOWN)
    engine.world.walls = list(engine.world.walls[:4])
    engine.world.walls_dissolved = True
    cw2 = engine.get_compiled_walls()
    assert cw2 is not cw1
    assert len(cw2) == 4


def test_native_extension_is_active() -> None:
    assert hasattr(_physics_cpp, "step_bullet_ccd")
    assert hasattr(_physics_cpp, "segment_hits_any_wall")
    assert hasattr(_physics_cpp, "CompiledWalls")
    assert sdk_physics.CompiledWalls is _physics_cpp.CompiledWalls


def test_segment_hits_any_wall_parity() -> None:
    maze = generate_maze_from_config(MazeConfig(map_size="large"), seed=17)
    walls = maze.walls
    cwalls = sdk_physics.compile_walls(walls)
    rng = random.Random(17)
    for _ in range(100):
        x1 = rng.uniform(20.0, maze.width - 20.0)
        y1 = rng.uniform(20.0, maze.height - 20.0)
        x2 = rng.uniform(20.0, maze.width - 20.0)
        y2 = rng.uniform(20.0, maze.height - 20.0)
        got_seq = sdk_physics.segment_hits_any_wall(x1, y1, x2, y2, walls)
        got_cmp = sdk_physics.segment_hits_any_wall(x1, y1, x2, y2, cwalls)
        assert got_seq == got_cmp
        # Verify against manual segment_intersection loop
        dx, dy = x2 - x1, y2 - y1
        expected = any(
            (hit := sdk_physics.segment_intersection(x1, y1, dx, dy, w.x1, w.y1, w.x2, w.y2)) is not None
            and 1e-4 < hit[0] < 1.0 - 1e-4
            for w in walls
        )
        assert got_cmp is expected

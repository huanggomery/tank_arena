from __future__ import annotations

import math

import numpy as np
import pytest

from helpers.assertions import bfs_reachable_cells
from tank_arena.core.config import MazeConfig, PhysicsConfig
from tank_arena.core.geometry import (
    CircleTarget,
    closest_point_on_segment,
    resolve_circle_walls,
    step_bullet_ccd,
    step_tank_kinematics,
    trace_laser_beam,
    trace_muzzle_spawn,
)
from tank_arena.core.maze import generate_maze, generate_maze_from_config
from tank_arena.core.types import WallSegment


# =============================================================================
# Feature #4: Tactical Loop Maze Generator & BFS
# =============================================================================


@pytest.mark.tier1
@pytest.mark.feature("F4")
def test_maze_presets_dimensions_and_outer_walls() -> None:
    expected = {
        "small": (10, 7),
        "medium": (13, 9),
        "large": (16, 11),
    }
    for size_name, (exp_cols, exp_rows) in expected.items():
        maze = generate_maze_from_config(MazeConfig(map_size=size_name), seed=42)
        assert (maze.cols, maze.rows) == (exp_cols, exp_rows)
        assert math.isclose(maze.width, exp_cols * 100.0)
        assert math.isclose(maze.height, exp_rows * 100.0)
        assert len(maze.outer_walls) == 4
        assert all(not w.is_inner for w in maze.outer_walls)


@pytest.mark.tier1
@pytest.mark.feature("F4")
def test_maze_full_connectivity_via_bfs_dist_and_wall_bfs() -> None:
    for size_name in ("small", "medium", "large"):
        for seed in (0, 7, 99):
            maze = generate_maze_from_config(MazeConfig(map_size=size_name), seed=seed)
            all_cells = {(c, r) for r in range(maze.rows) for c in range(maze.cols)}
            assert set(maze.bfs_dist.keys()) == all_cells

            reachable_from_walls = bfs_reachable_cells(
                cols=maze.cols,
                rows=maze.rows,
                cell_size=maze.cell_size,
                walls=maze.walls,
                start=maze.safe_center,
            )
            assert reachable_from_walls == all_cells


@pytest.mark.tier1
@pytest.mark.feature("F4")
def test_maze_inner_wall_count_matches_loop_ratio_formula() -> None:
    for size_name in ("small", "medium", "large"):
        cfg = MazeConfig(map_size=size_name, loop_ratio=0.28)
        maze = generate_maze_from_config(cfg, seed=123)
        closed_tree_edges = (maze.cols - 1) * (maze.rows - 1)
        expected_inner = closed_tree_edges - round(closed_tree_edges * 0.28)
        assert len(maze.inner_walls) == expected_inner
        assert len(maze.walls) == expected_inner + 4


@pytest.mark.tier1
@pytest.mark.feature("F4")
def test_maze_deterministic_seed_reproducibility_and_variation() -> None:
    m1 = generate_maze(10, 7, loop_ratio=0.28, seed=2025)
    m2 = generate_maze(10, 7, loop_ratio=0.28, seed=2025)
    m3 = generate_maze(10, 7, loop_ratio=0.28, seed=2026)

    assert m1.walls == m2.walls
    assert m1.adj == m2.adj
    assert m1.bfs_dist == m2.bfs_dist
    assert m1.safe_center == m2.safe_center
    assert m1.walls != m3.walls


@pytest.mark.tier1
@pytest.mark.feature("F4")
def test_maze_safe_center_bfs_distance_monotonicity_and_adj_validity() -> None:
    maze = generate_maze(10, 7, loop_ratio=0.28, seed=11)
    assert maze.safe_center == (5, 3)
    assert maze.bfs_dist[maze.safe_center] == 0
    assert maze.max_bfs_dist == max(maze.bfs_dist.values())

    for cell, neighbors in maze.adj.items():
        for nb in neighbors:
            assert cell in maze.adj[nb]
            manhattan = abs(cell[0] - nb[0]) + abs(cell[1] - nb[1])
            assert manhattan == 1
            assert abs(maze.bfs_dist[cell] - maze.bfs_dist[nb]) <= 1

        if cell != maze.safe_center:
            assert any(
                maze.bfs_dist[nb] == maze.bfs_dist[cell] - 1 for nb in neighbors
            )


@pytest.mark.tier1
@pytest.mark.feature("F4")
def test_maze_cell_center_and_world_to_cell_roundtrip() -> None:
    maze = generate_maze(7, 5, loop_ratio=0.28, cell_size=100.0, seed=5)
    for r in range(maze.rows):
        for c in range(maze.cols):
            cx, cy = maze.cell_center(c, r)
            assert math.isclose(cx, (c + 0.5) * 100.0)
            assert math.isclose(cy, (r + 0.5) * 100.0)
            assert maze.world_to_cell(cx, cy) == (c, r)


@pytest.mark.tier2
@pytest.mark.feature("F4")
def test_maze_loop_ratio_zero_vs_one() -> None:
    tree_only = generate_maze(7, 5, loop_ratio=0.0, seed=17)
    assert len(tree_only.inner_walls) == (7 - 1) * (5 - 1)
    assert len(bfs_reachable_cells(7, 5, 100.0, tree_only.walls, tree_only.safe_center)) == 35

    fully_open = generate_maze(7, 5, loop_ratio=1.0, seed=17)
    assert len(fully_open.inner_walls) == 0
    assert len(fully_open.walls) == 4
    assert len(bfs_reachable_cells(7, 5, 100.0, fully_open.walls, fully_open.safe_center)) == 35


@pytest.mark.tier2
@pytest.mark.feature("F4")
def test_maze_loop_ratio_out_of_range_clamping() -> None:
    low_clamped = generate_maze(7, 5, loop_ratio=-0.75, seed=33)
    zero_exact = generate_maze(7, 5, loop_ratio=0.0, seed=33)
    assert low_clamped.walls == zero_exact.walls

    high_clamped = generate_maze(7, 5, loop_ratio=2.5, seed=33)
    one_exact = generate_maze(7, 5, loop_ratio=1.0, seed=33)
    assert high_clamped.walls == one_exact.walls


@pytest.mark.tier2
@pytest.mark.feature("F4")
def test_maze_minimum_2x2_and_invalid_dimensions_raise_value_error() -> None:
    tiny = generate_maze(2, 2, loop_ratio=0.0, seed=1)
    assert len(tiny.bfs_dist) == 4
    assert len(tiny.inner_walls) == 1
    assert bfs_reachable_cells(2, 2, 100.0, tiny.walls, tiny.safe_center) == {
        (0, 0),
        (1, 0),
        (0, 1),
        (1, 1),
    }

    for cols, rows, cell_size in (
        (1, 5, 100.0),
        (5, 1, 100.0),
        (0, 0, 100.0),
        (4, 4, 0.0),
        (4, 4, -50.0),
    ):
        with pytest.raises(ValueError):
            generate_maze(cols, rows, cell_size=cell_size)


@pytest.mark.tier2
@pytest.mark.feature("F4")
def test_maze_world_to_cell_boundary_clamping() -> None:
    maze = generate_maze(7, 5, cell_size=100.0, seed=4)
    assert maze.world_to_cell(-250.0, -10.0) == (0, 0)
    assert maze.world_to_cell(0.0, 0.0) == (0, 0)
    assert maze.world_to_cell(maze.width, maze.height) == (6, 4)
    assert maze.world_to_cell(maze.width + 999.0, maze.height + 999.0) == (6, 4)


@pytest.mark.tier2
@pytest.mark.feature("F4")
def test_maze_explicit_rng_matches_seed_determinism() -> None:
    via_seed = generate_maze(10, 7, loop_ratio=0.28, seed=888)
    via_rng = generate_maze(10, 7, loop_ratio=0.28, rng=np.random.default_rng(888))
    assert via_seed.walls == via_rng.walls
    assert via_seed.adj == via_rng.adj
    assert via_seed.bfs_dist == via_rng.bfs_dist


@pytest.mark.tier2
@pytest.mark.feature("F4")
def test_maze_custom_cell_size_scales_dimensions_and_walls() -> None:
    maze = generate_maze(7, 5, loop_ratio=0.28, cell_size=64.0, seed=12)
    assert math.isclose(maze.width, 7 * 64.0)
    assert math.isclose(maze.height, 5 * 64.0)
    assert maze.cell_center(0, 0) == (32.0, 32.0)
    for w in maze.walls:
        assert 0.0 <= w.x1 <= maze.width and 0.0 <= w.x2 <= maze.width
        assert 0.0 <= w.y1 <= maze.height and 0.0 <= w.y2 <= maze.height
    assert len(bfs_reachable_cells(7, 5, 64.0, maze.walls, maze.safe_center)) == 35


# =============================================================================
# Feature #5: Tank Movement & Wall Sliding
# =============================================================================


@pytest.mark.tier1
@pytest.mark.feature("F5")
def test_tank_forward_backward_and_idle_speeds_at_60hz() -> None:
    cfg = PhysicsConfig()
    dt = cfg.dt

    fx, fy, fa = step_tank_kinematics(
        200.0, 200.0, 0.0, move=1, turn=0, walls=[], arena_width=700.0, arena_height=500.0, dt=dt
    )
    assert math.isclose(fx, 200.0 + cfg.forward_speed * dt, abs_tol=1e-9)
    assert math.isclose(fy, 200.0, abs_tol=1e-9)
    assert math.isclose(fa, 0.0, abs_tol=1e-9)

    bx, by, ba = step_tank_kinematics(
        200.0, 200.0, 0.0, move=-1, turn=0, walls=[], arena_width=700.0, arena_height=500.0, dt=dt
    )
    assert math.isclose(bx, 200.0 - cfg.backward_speed * dt, abs_tol=1e-9)
    assert math.isclose(by, 200.0, abs_tol=1e-9)
    assert math.isclose(ba, 0.0, abs_tol=1e-9)

    ix, iy, ia = step_tank_kinematics(
        200.0, 200.0, 1.0, move=0, turn=0, walls=[], arena_width=700.0, arena_height=500.0, dt=dt
    )
    assert (ix, iy, ia) == (200.0, 200.0, 1.0)


@pytest.mark.tier1
@pytest.mark.feature("F5")
def test_tank_turn_rate_and_turn_before_move_kinematics() -> None:
    cfg = PhysicsConfig()
    dt = cfg.dt
    expected_angle = cfg.turn_speed * dt

    x, y, angle = step_tank_kinematics(
        300.0, 250.0, 0.0, move=1, turn=1, walls=[], arena_width=700.0, arena_height=500.0, dt=dt
    )
    assert math.isclose(angle, expected_angle, abs_tol=1e-9)
    assert math.isclose(x, 300.0 + math.cos(expected_angle) * cfg.forward_speed * dt, abs_tol=1e-9)
    assert math.isclose(y, 250.0 + math.sin(expected_angle) * cfg.forward_speed * dt, abs_tol=1e-9)


@pytest.mark.tier1
@pytest.mark.feature("F5")
def test_tank_head_on_wall_stops_cleanly_at_tank_radius() -> None:
    wall = WallSegment(x1=200.0, y1=0.0, x2=200.0, y2=300.0, is_inner=True)
    x, y, angle = 185.0, 150.0, 0.0
    for _ in range(30):
        x, y, angle = step_tank_kinematics(
            x, y, angle, move=1, turn=0, walls=[wall], arena_width=700.0, arena_height=500.0, dt=1.0 / 60.0
        )
    assert math.isclose(x, 200.0 - 14.0, abs_tol=1e-6)
    assert math.isclose(y, 150.0, abs_tol=1e-6)


@pytest.mark.tier1
@pytest.mark.feature("F5")
def test_tank_diagonal_wall_sliding_preserves_tangential_motion() -> None:
    wall = WallSegment(x1=200.0, y1=0.0, x2=200.0, y2=400.0, is_inner=True)
    dt = 1.0 / 60.0
    angle = math.pi / 4.0  # +X, +Y diagonal
    x, y = 186.0, 100.0
    start_y = y

    for _ in range(60):
        x, y, angle = step_tank_kinematics(
            x, y, angle, move=1, turn=0, walls=[wall], arena_width=700.0, arena_height=500.0, dt=dt
        )

    assert math.isclose(x, 200.0 - 14.0, abs_tol=1e-5)
    expected_dy = math.sin(angle) * 150.0 * 1.0
    assert math.isclose(y - start_y, expected_dy, rel_tol=1e-4, abs_tol=1e-3)


@pytest.mark.tier1
@pytest.mark.feature("F5")
def test_tank_outer_arena_boundary_clamping() -> None:
    dt = 1.0 / 60.0
    r = 14.0

    # Push past left/top corner
    x, y, _ = step_tank_kinematics(
        r, r, math.pi, move=1, turn=0, walls=[], arena_width=700.0, arena_height=500.0, dt=dt
    )
    assert x >= r - 1e-9 and y >= r - 1e-9

    # Push past right/bottom corner
    x2, y2, _ = step_tank_kinematics(
        700.0 - r, 500.0 - r, 0.25, move=1, turn=0, walls=[], arena_width=700.0, arena_height=500.0, dt=dt
    )
    assert x2 <= 700.0 - r + 1e-9 and y2 <= 500.0 - r + 1e-9


@pytest.mark.tier1
@pytest.mark.feature("F5")
def test_tank_multi_tick_maze_traversal_maintains_wall_clearance() -> None:
    maze = generate_maze(7, 5, loop_ratio=0.28, seed=42)
    x, y = maze.cell_center(maze.safe_center[0], maze.safe_center[1])
    angle = 0.0
    dt = 1.0 / 60.0

    for tick in range(180):
        turn = 1 if (tick // 30) % 2 == 0 else -1
        x, y, angle = step_tank_kinematics(
            x, y, angle, move=1, turn=turn, walls=maze.walls, arena_width=maze.width, arena_height=maze.height, dt=dt
        )
        assert 14.0 - 1e-5 <= x <= maze.width - 14.0 + 1e-5
        assert 14.0 - 1e-5 <= y <= maze.height - 14.0 + 1e-5
        for w in maze.walls:
            cx, cy = closest_point_on_segment(x, y, w.x1, w.y1, w.x2, w.y2)
            assert math.hypot(x - cx, y - cy) >= 14.0 - 1e-4


@pytest.mark.tier2
@pytest.mark.feature("F5")
def test_tank_exposed_wall_tip_sliding() -> None:
    tip_wall = WallSegment(x1=200.0, y1=100.0, x2=200.0, y2=200.0, is_inner=True)
    x, y, angle = 186.0, 102.0, -0.35  # grazing past exposed endpoint (200, 100)
    for _ in range(40):
        x, y, angle = step_tank_kinematics(
            x, y, angle, move=1, turn=0, walls=[tip_wall], arena_width=700.0, arena_height=500.0, dt=1.0 / 60.0
        )
        cx, cy = closest_point_on_segment(x, y, tip_wall.x1, tip_wall.y1, tip_wall.x2, tip_wall.y2)
        assert math.hypot(x - cx, y - cy) >= 14.0 - 1e-5
    assert x > 186.0 and y < 100.0


@pytest.mark.tier2
@pytest.mark.feature("F5")
def test_tank_collinear_wall_seam_sliding() -> None:
    walls = [
        WallSegment(x1=200.0, y1=0.0, x2=200.0, y2=100.0, is_inner=True),
        WallSegment(x1=200.0, y1=100.0, x2=200.0, y2=200.0, is_inner=True),
    ]
    x, y, angle = 186.0, 90.0, math.pi / 4.0
    for _ in range(40):
        x, y, angle = step_tank_kinematics(
            x, y, angle, move=1, turn=0, walls=walls, arena_width=700.0, arena_height=500.0, dt=1.0 / 60.0
        )
        assert math.isclose(x, 186.0, abs_tol=1e-5)
    assert y > 110.0  # crossed the seam at y=100 smoothly


@pytest.mark.tier2
@pytest.mark.feature("F5")
def test_tank_90_degree_inner_corner_settling() -> None:
    walls = [
        WallSegment(x1=200.0, y1=0.0, x2=200.0, y2=200.0, is_inner=True),
        WallSegment(x1=0.0, y1=200.0, x2=200.0, y2=200.0, is_inner=True),
    ]
    x, y, angle = 175.0, 175.0, math.pi / 4.0
    for _ in range(60):
        x, y, angle = step_tank_kinematics(
            x, y, angle, move=1, turn=0, walls=walls, arena_width=700.0, arena_height=500.0, dt=1.0 / 60.0
        )
    assert math.isclose(x, 200.0 - 14.0, abs_tol=1e-5)
    assert math.isclose(y, 200.0 - 14.0, abs_tol=1e-5)


@pytest.mark.tier2
@pytest.mark.feature("F5")
def test_resolve_circle_walls_zero_distance_overlap_ejects_safely() -> None:
    wall = WallSegment(x1=200.0, y1=0.0, x2=200.0, y2=300.0, is_inner=True)
    # Circle center placed directly on wall segment (x=200.0), coming from prev_x=190.0
    nx, ny = resolve_circle_walls(
        x=200.0,
        y=150.0,
        prev_x=190.0,
        prev_y=150.0,
        radius=14.0,
        walls=[wall],
        arena_width=700.0,
        arena_height=500.0,
    )
    assert math.isfinite(nx) and math.isfinite(ny)
    assert math.isclose(nx, 200.0 - 14.0, abs_tol=1e-6)
    assert math.isclose(ny, 150.0, abs_tol=1e-6)


@pytest.mark.tier2
@pytest.mark.feature("F5")
def test_tank_input_clamping_and_zero_dt() -> None:
    x, y, a = step_tank_kinematics(
        150.0, 150.0, 0.5, move=99, turn=-42, walls=[], arena_width=700.0, arena_height=500.0, dt=1.0 / 60.0
    )
    clamped_x, clamped_y, clamped_a = step_tank_kinematics(
        150.0, 150.0, 0.5, move=1, turn=-1, walls=[], arena_width=700.0, arena_height=500.0, dt=1.0 / 60.0
    )
    assert (x, y, a) == (clamped_x, clamped_y, clamped_a)

    zx, zy, za = step_tank_kinematics(
        150.0, 150.0, 0.5, move=1, turn=1, walls=[], arena_width=700.0, arena_height=500.0, dt=0.0
    )
    assert (zx, zy, za) == (150.0, 150.0, 0.5)


@pytest.mark.tier2
@pytest.mark.feature("F5")
def test_tank_angle_tau_wrapping_both_directions() -> None:
    _, _, neg_wrap = step_tank_kinematics(
        200.0, 200.0, 0.01, move=0, turn=-1, walls=[], arena_width=700.0, arena_height=500.0, dt=1.0 / 60.0
    )
    assert 0.0 <= neg_wrap < math.tau

    _, _, pos_wrap = step_tank_kinematics(
        200.0, 200.0, math.tau - 0.01, move=0, turn=1, walls=[], arena_width=700.0, arena_height=500.0, dt=1.0 / 60.0
    )
    assert 0.0 <= pos_wrap < math.tau


# =============================================================================
# Feature #6: Swept Segment CCD & Laser Raycast
# =============================================================================


@pytest.mark.tier1
@pytest.mark.feature("F6")
def test_bullet_free_flight_260_px_per_sec() -> None:
    dt = 1.0 / 60.0
    res = step_bullet_ccd(
        x=100.0,
        y=100.0,
        vx=260.0,
        vy=0.0,
        bounces_left=6,
        walls=[],
        dt=dt,
    )
    assert math.isclose(res.x, 100.0 + 260.0 * dt, abs_tol=1e-9)
    assert math.isclose(res.y, 100.0, abs_tol=1e-9)
    assert res.bounces_this_step == 0
    assert res.bounces_left == 6
    assert res.hit_target_id is None
    assert res.destroyed_by_bounce_limit is False


@pytest.mark.tier1
@pytest.mark.feature("F6")
def test_bullet_specular_reflection_preserves_speed_and_decrements_bounces() -> None:
    wall = WallSegment(x1=200.0, y1=0.0, x2=200.0, y2=300.0, is_inner=True)
    speed = 260.0
    vx = speed * math.cos(math.pi / 6.0)
    vy = speed * math.sin(math.pi / 6.0)

    res = step_bullet_ccd(
        x=198.0,
        y=100.0,
        vx=vx,
        vy=vy,
        bounces_left=6,
        walls=[wall],
        dt=1.0 / 60.0,
    )
    assert res.bounces_this_step == 1
    assert res.bounces_left == 5
    assert math.isclose(res.vx, -vx, abs_tol=1e-6)
    assert math.isclose(res.vy, vy, abs_tol=1e-6)
    assert math.isclose(math.hypot(res.vx, res.vy), speed, abs_tol=1e-6)
    assert res.x < 200.0
    assert len(res.path_points) >= 3


@pytest.mark.tier1
@pytest.mark.feature("F6")
def test_bullet_max_6_bounces_dissipates_on_7th_wall_hit() -> None:
    walls = [
        WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=200.0),
        WallSegment(x1=120.0, y1=0.0, x2=120.0, y2=200.0),
    ]
    x, y, vx, vy = 110.0, 100.0, 260.0, 0.0
    bounces_left = 6
    total_bounces = 0
    destroyed = False

    for _ in range(120):
        res = step_bullet_ccd(x, y, vx, vy, bounces_left, walls, dt=1.0 / 60.0)
        total_bounces += res.bounces_this_step
        x, y, vx, vy, bounces_left = res.x, res.y, res.vx, res.vy, res.bounces_left
        if res.destroyed_by_bounce_limit:
            destroyed = True
            break

    assert destroyed is True
    assert total_bounces == 6
    assert bounces_left == 0


@pytest.mark.tier1
@pytest.mark.feature("F6")
def test_trace_muzzle_spawn_near_wall_reflects_into_arena() -> None:
    wall = WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=200.0, is_inner=True)
    # Tank at x=86 (touching wall x=100 with r=14), barrel=20 pointing right (+X)
    spawn = trace_muzzle_spawn(
        tank_x=86.0,
        tank_y=100.0,
        angle=0.0,
        barrel_length=20.0,
        bullet_speed=260.0,
        max_bounces=6,
        walls=[wall],
    )
    assert spawn.destroyed is False
    assert spawn.bounce_count == 1
    assert spawn.bounces_left == 5
    assert spawn.x < 100.0
    assert math.isclose(spawn.x, 94.0, abs_tol=1e-3)
    assert math.isclose(spawn.vx, -260.0, abs_tol=1e-6)


@pytest.mark.tier1
@pytest.mark.feature("F6")
def test_trace_laser_beam_12_cells_5_bounces_and_piercing() -> None:
    box_walls = [
        WallSegment(x1=0.0, y1=0.0, x2=300.0, y2=0.0),
        WallSegment(x1=300.0, y1=0.0, x2=300.0, y2=300.0),
        WallSegment(x1=0.0, y1=300.0, x2=300.0, y2=300.0),
        WallSegment(x1=0.0, y1=0.0, x2=0.0, y2=300.0),
    ]
    # Max length truncation at 1200.0 px (12.0 cells)
    long_beam = trace_laser_beam(
        origin_x=50.0,
        origin_y=50.0,
        angle=0.23,
        walls=box_walls,
        max_length=1200.0,
        max_bounces=10,
    )
    assert math.isclose(long_beam.total_length, 1200.0, abs_tol=1e-3)

    # Max 5 bounces cap (6 segments -> 7 vertices)
    bounced_beam = trace_laser_beam(
        origin_x=150.0,
        origin_y=150.0,
        angle=0.0,
        walls=box_walls,
        max_length=5000.0,
        max_bounces=5,
    )
    assert bounced_beam.bounces_used == 5
    assert len(bounced_beam.points) == 7

    # Piercing multiple collinear targets in distance order
    targets = [
        CircleTarget(target_id="far", x=220.0, y=150.0, radius=14.0),
        CircleTarget(target_id="near", x=120.0, y=150.0, radius=14.0),
    ]
    pierce = trace_laser_beam(
        origin_x=50.0,
        origin_y=150.0,
        angle=0.0,
        walls=[WallSegment(x1=280.0, y1=0.0, x2=280.0, y2=300.0)],
        targets=targets,
        max_length=260.0,
        max_bounces=0,
    )
    assert [h.target_id for h in pierce.hits] == ["near", "far"]


@pytest.mark.tier1
@pytest.mark.feature("F6")
def test_bullet_hits_circle_target_before_wall() -> None:
    wall = WallSegment(x1=200.0, y1=0.0, x2=200.0, y2=200.0)
    target = CircleTarget(target_id="enemy", x=100.0, y=50.0, radius=14.0)
    res = step_bullet_ccd(
        x=70.0,
        y=50.0,
        vx=260.0,
        vy=0.0,
        bounces_left=6,
        walls=[wall],
        dt=0.2,
        targets=[target],
        bullet_radius=4.0,
    )
    assert res.hit_target_id == "enemy"
    assert res.hit_pos is not None
    assert math.isclose(res.hit_pos[0], 100.0 - 18.0, abs_tol=1e-6)


@pytest.mark.tier2
@pytest.mark.feature("F6")
def test_bullet_exact_90_degree_corner_single_substep_reflection() -> None:
    corner_walls = [
        WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=100.0),
        WallSegment(x1=0.0, y1=100.0, x2=100.0, y2=100.0),
    ]
    # Approaches (100, 100) along exact 45-degree diagonal
    res = step_bullet_ccd(
        x=98.0,
        y=98.0,
        vx=200.0,
        vy=200.0,
        bounces_left=6,
        walls=corner_walls,
        dt=1.0 / 60.0,
    )
    assert res.bounces_this_step == 1
    assert res.bounces_left == 5
    assert res.vx < 0.0 and res.vy < 0.0
    assert res.x < 100.0 and res.y < 100.0


@pytest.mark.tier2
@pytest.mark.feature("F6")
def test_bullet_near_corner_two_substep_double_bounce_in_one_tick() -> None:
    corner_walls = [
        WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=100.0),
        WallSegment(x1=0.0, y1=100.0, x2=100.0, y2=100.0),
    ]
    # Slightly off-diagonal so wall hits are separated by > T_TIE_EPS within 1 tick
    res = step_bullet_ccd(
        x=98.0,
        y=98.5,
        vx=260.0,
        vy=260.0,
        bounces_left=6,
        walls=corner_walls,
        dt=1.0 / 60.0,
    )
    assert res.bounces_this_step == 2
    assert res.bounces_left == 4
    assert res.vx < 0.0 and res.vy < 0.0
    assert res.x < 100.0 and res.y < 100.0


@pytest.mark.tier2
@pytest.mark.feature("F6")
def test_bullet_high_speed_closed_cell_non_tunneling() -> None:
    closed_cell = [
        WallSegment(x1=0.0, y1=0.0, x2=100.0, y2=0.0),
        WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=100.0),
        WallSegment(x1=0.0, y1=100.0, x2=100.0, y2=100.0),
        WallSegment(x1=0.0, y1=0.0, x2=0.0, y2=100.0),
    ]
    x, y, vx, vy = 50.0, 50.0, 2000.0, 1300.0
    bounces = 1000
    for _ in range(60):
        res = step_bullet_ccd(
            x, y, vx, vy, bounces, closed_cell, dt=1.0 / 60.0, max_substeps=10
        )
        x, y, vx, vy, bounces = res.x, res.y, res.vx, res.vy, res.bounces_left
        assert 0.0 <= x <= 100.0
        assert 0.0 <= y <= 100.0


@pytest.mark.tier2
@pytest.mark.feature("F6")
def test_bullet_and_laser_wall_occlusion_blocks_target_behind_wall() -> None:
    wall = WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=200.0, is_inner=True)
    occluded = CircleTarget(target_id="behind", x=120.0, y=100.0, radius=14.0)
    post_bounce = CircleTarget(target_id="after_bounce", x=40.0, y=100.0, radius=14.0)

    bullet_res = step_bullet_ccd(
        x=90.0,
        y=100.0,
        vx=260.0,
        vy=0.0,
        bounces_left=6,
        walls=[wall],
        dt=0.1,
        targets=[occluded],
        bullet_radius=4.0,
    )
    assert bullet_res.hit_target_id is None
    assert bullet_res.bounces_this_step == 1
    assert bullet_res.x < 100.0

    laser_res = trace_laser_beam(
        origin_x=70.0,
        origin_y=100.0,
        angle=0.0,
        walls=[wall],
        targets=[occluded, post_bounce],
        max_length=150.0,
        max_bounces=1,
    )
    hit_ids = [h.target_id for h in laser_res.hits]
    assert "behind" not in hit_ids
    assert "after_bounce" in hit_ids


@pytest.mark.tier2
@pytest.mark.feature("F6")
def test_bullet_target_filter_self_damage_grace_vs_post_bounce() -> None:
    wall = WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=200.0, is_inner=True)
    shooter = CircleTarget(target_id="shooter", x=80.0, y=100.0, radius=14.0)

    # Grace rejects direct hit (bounces_so_far == 0) but allows hit after wall bounce (bounces_so_far >= 1)
    res = step_bullet_ccd(
        x=95.0,
        y=100.0,
        vx=260.0,
        vy=0.0,
        bounces_left=6,
        walls=[wall],
        dt=0.1,
        targets=[shooter],
        bullet_radius=4.0,
        target_filter=lambda tid, bounces, _t: tid != "shooter" or bounces >= 1,
    )
    assert res.bounces_this_step == 1
    assert res.hit_target_id == "shooter"


@pytest.mark.tier2
@pytest.mark.feature("F6")
def test_laser_degenerate_zero_length_zero_bounces_and_zero_length_wall() -> None:
    zero_len = trace_laser_beam(50.0, 50.0, 0.0, walls=[], max_length=0.0, max_bounces=5)
    assert zero_len.points == ((50.0, 50.0),)
    assert zero_len.hits == ()
    assert zero_len.total_length == 0.0
    assert zero_len.bounces_used == 0

    wall = WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=100.0)
    zero_bounce = trace_laser_beam(50.0, 50.0, 0.0, walls=[wall], max_length=500.0, max_bounces=0)
    assert zero_bounce.points == ((50.0, 50.0), (100.0, 50.0))
    assert math.isclose(zero_bounce.total_length, 50.0, abs_tol=1e-6)
    assert zero_bounce.bounces_used == 0

    degen_wall = WallSegment(x1=100.0, y1=50.0, x2=100.0, y2=50.0)
    safe = trace_laser_beam(50.0, 50.0, 0.0, walls=[degen_wall], max_length=100.0, max_bounces=2)
    assert math.isfinite(safe.total_length)
    assert all(math.isfinite(px) and math.isfinite(py) for px, py in safe.points)

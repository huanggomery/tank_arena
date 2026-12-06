from __future__ import annotations

import ast
import math
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from tank_arena.core.config import MatchConfig, MazeConfig, PhysicsConfig
from tank_arena.core.geometry import (
    CircleTarget,
    step_bullet_ccd,
    step_tank_kinematics,
    trace_laser_beam,
    trace_muzzle_spawn,
)
from tank_arena.core.maze import (
    generate_maze,
    generate_maze_from_config,
    resolve_maze_dimensions,
)
from tank_arena.core.types import WallSegment, WorldState

REPO_ROOT = Path(__file__).resolve().parents[2]
CORE_DIR = REPO_ROOT / "backend" / "tank_arena" / "core"
SDK_DIRS = [
    REPO_ROOT / "backend" / "tank_arena" / "sdk",
    REPO_ROOT / "backend" / "tank_arena_sdk",
]

FORBIDDEN_CORE_MODULES = {
    "fastapi",
    "uvicorn",
    "starlette",
    "websockets",
    "asyncio",
    "importlib",
    "time",
}
FORBIDDEN_SDK_MODULES = FORBIDDEN_CORE_MODULES | {"numpy", "tank_arena.core"}


def _collect_imported_modules(py_file: Path) -> set[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module)
            imported.add(node.module.split(".")[0])
    return imported


# ---------------------------------------------------------------------------
# 1. AST Forbidden-Import Scan & Config Checks
# ---------------------------------------------------------------------------


def test_core_has_zero_forbidden_imports() -> None:
    py_files = sorted(CORE_DIR.rglob("*.py"))
    assert py_files, "Expected core/*.py files to exist"
    for py_file in py_files:
        imported = _collect_imported_modules(py_file)
        violations = imported & FORBIDDEN_CORE_MODULES
        assert not violations, f"Forbidden imports in {py_file}: {sorted(violations)}"


def test_sdk_has_zero_forbidden_imports() -> None:
    py_files = sorted(p for d in SDK_DIRS for p in d.rglob("*.py"))
    assert py_files, "Expected sdk/*.py files to exist"
    for py_file in py_files:
        imported = _collect_imported_modules(py_file)
        for mod in imported:
            root = mod.split(".")[0]
            assert root not in FORBIDDEN_CORE_MODULES, f"Forbidden import {mod} in {py_file}"
            assert root != "numpy", f"numpy must not be imported in SDK {py_file}"
            assert not mod.startswith("tank_arena.core"), f"SDK must not import core in {py_file}"


def test_config_and_worldstate_defaults() -> None:
    phys = PhysicsConfig()
    assert math.isclose(phys.dt, 1.0 / 60.0)
    assert phys.cell_size == 100.0
    assert phys.tank_radius == 14.0
    assert phys.bullet_radius == 4.0
    assert phys.barrel_length == 20.0
    assert phys.pickup_radius == 24.0
    assert phys.forward_speed == 150.0
    assert phys.backward_speed == 100.0
    assert phys.acceleration == 900.0
    assert phys.deceleration == 1100.0
    assert phys.turn_speed == 3.4
    assert phys.bullet_speed == 340.0
    assert phys.max_ammo == 7
    assert phys.fire_cooldown == 0.2
    assert phys.ammo_refill_interval == 0.9
    assert phys.bullet_lifetime == 6.0
    assert phys.bullet_max_bounces == 6
    assert phys.self_damage_grace == 0.15
    assert phys.tank_max_hp == 1
    assert phys.hit_flash_duration == 0.12

    with pytest.raises(ValidationError):
        PhysicsConfig(tank_max_hp=0)
    with pytest.raises(ValidationError):
        PhysicsConfig(tank_max_hp=11)

    assert (MazeConfig(map_size="small").cols, MazeConfig(map_size="small").rows) == (10, 7)
    assert (MazeConfig(map_size="medium").cols, MazeConfig(map_size="medium").rows) == (13, 9)
    assert (MazeConfig(map_size="large").cols, MazeConfig(map_size="large").rows) == (16, 11)
    custom = MazeConfig(map_size="medium", cols=11)
    assert (custom.cols, custom.rows) == (11, 9)

    cfg = MatchConfig()
    assert cfg.maze.loop_ratio == 0.28
    world = WorldState(cols=7, rows=5, cell_size=100.0)
    assert world.hazard_cells == []
    assert world.warning_cells == []
    assert world.zones == []
    assert world.objectives == []


# ---------------------------------------------------------------------------
# 2. Bot SDK Contracts
# ---------------------------------------------------------------------------


def test_sdk_imports_and_alias() -> None:
    import tank_arena.sdk as internal_sdk
    import tank_arena_sdk as public_sdk

    assert public_sdk.BaseBot is internal_sdk.BaseBot
    assert public_sdk.Observation is internal_sdk.Observation
    assert public_sdk.Action is internal_sdk.Action
    assert public_sdk.TankView is internal_sdk.TankView
    assert public_sdk.SelfTankView is internal_sdk.SelfTankView


def test_action_defaults_and_validation() -> None:
    from tank_arena_sdk import Action

    default_act = Action()
    assert default_act.move == 0
    assert default_act.turn == 0
    assert default_act.fire is False
    assert default_act.interact is False
    assert default_act.skill == 0

    np_act = Action(move=np.int64(1), turn=np.int64(-1), fire=True, interact=True, skill=2)
    assert np_act.move == 1
    assert np_act.turn == -1
    assert np_act.fire is True
    assert np_act.interact is True
    assert np_act.skill == 2

    with pytest.raises(ValidationError):
        Action(move=2)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        Action(turn=-2)  # type: ignore[arg-type]


def test_observation_frozen_immutability() -> None:
    from tank_arena_sdk import (
        Action,
        ActiveWeaponView,
        BuffView,
        BulletView,
        MapInfoView,
        MatchView,
        Observation,
        PowerUpView,
        SelfTankView,
        TankView,
        WallView,
    )

    self_tank = SelfTankView(
        id="p1",
        team_id=None,
        x=50.0,
        y=50.0,
        angle=0.0,
        hp=1,
        max_hp=1,
        alive=True,
        invuln=False,
        active_weapon=ActiveWeaponView(id="laser", remaining_time=5.0, charges=1),
        buffs=[BuffView(id="shield", stacks=3, remaining_time=6.0)],
        ammo=5,
        max_ammo=5,
        fire_cooldown=0.0,
        invuln_timer=0.0,
    )
    obs = Observation(
        self_tank=self_tank,
        tanks=[TankView(**self_tank.model_dump(exclude={"ammo", "max_ammo", "fire_cooldown", "invuln_timer"}))],
        bullets=[BulletView(id="b1", x=60.0, y=50.0, vx=260.0, vy=0.0, bounces_left=6, age=0.1, owner_id="p1")],
        powerups=[PowerUpView(id="pu1", item_type="shield", slot="buff", x=150.0, y=150.0)],
        walls=[WallView(x1=0.0, y1=0.0, x2=700.0, y2=0.0)],
        hazard_cells=[(0, 0)],
        warning_cells=[(1, 0)],
        safe_center=(3, 2),
        final_showdown=False,
        match=MatchView(
            mode_id="free_for_all",
            round_index=1,
            total_rounds=10,
            elapsed=1.0,
            time_left=89.0,
            scores={"p1": 0},
            tick=60,
        ),
        map_info=MapInfoView(cols=7, rows=5, cell_size=100.0),
    )

    with pytest.raises(ValidationError):
        obs.final_showdown = True  # type: ignore[misc]
    with pytest.raises(ValidationError):
        obs.self_tank.x = 999.0  # type: ignore[misc]
    with pytest.raises(ValidationError):
        Action().fire = True  # type: ignore[misc]


def test_basebot_abstract_contract() -> None:
    from tank_arena_sdk import Action, BaseBot, Observation

    with pytest.raises(TypeError):
        BaseBot()  # type: ignore[abstract]

    class EchoBot(BaseBot):
        name = "EchoBot"

        def act(self, obs: Observation) -> Action:
            return Action(move=1)

    bot = EchoBot()
    assert bot.name == "EchoBot"
    assert bot.on_round_start({"cols": 7, "rows": 5}, {}) is None


# ---------------------------------------------------------------------------
# 3. Maze Generation & BFS
# ---------------------------------------------------------------------------


def test_maze_presets_dimensions_and_outer_walls() -> None:
    expected = {"small": (10, 7), "medium": (13, 9), "large": (16, 11)}
    for size_name, (cols, rows) in expected.items():
        maze = generate_maze_from_config(MazeConfig(map_size=size_name), seed=42)  # type: ignore[arg-type]
        assert (maze.cols, maze.rows) == (cols, rows)
        assert maze.cell_size == 100.0
        assert (maze.width, maze.height) == (cols * 100.0, rows * 100.0)
        assert len(maze.outer_walls) == 4
        assert all(not w.is_inner for w in maze.outer_walls)


def test_maze_deterministic_seed_repeatability() -> None:
    m1 = generate_maze(7, 5, loop_ratio=0.28, seed=12345)
    m2 = generate_maze(7, 5, loop_ratio=0.28, seed=12345)
    m3 = generate_maze(7, 5, loop_ratio=0.28, seed=99999)

    assert m1.walls == m2.walls
    assert m1.adj == m2.adj
    assert m1.bfs_dist == m2.bfs_dist
    assert m1.walls != m3.walls


def test_maze_dfs_100pct_connectivity() -> None:
    for seed in (0, 1, 7, 42, 1337):
        for ratio in (0.0, 0.28):
            maze = generate_maze(10, 7, loop_ratio=ratio, seed=seed)
            assert len(maze.bfs_dist) == 70


def test_maze_loop_ratio_exact_wall_counts() -> None:
    expected_inner = {"small": 39, "medium": 69, "large": 108}
    for size_name, inner_count in expected_inner.items():
        maze = generate_maze_from_config(MazeConfig(map_size=size_name), seed=2026)  # type: ignore[arg-type]
        assert len(maze.inner_walls) == inner_count
        assert len(maze.walls) == inner_count + 4


def test_maze_bfs_distances_and_no_wall_shortcuts() -> None:
    maze = generate_maze(7, 5, loop_ratio=0.28, seed=77)
    assert maze.safe_center == (3, 2)
    assert maze.bfs_dist[maze.safe_center] == 0

    inner_seg_coords = {(w.x1, w.y1, w.x2, w.y2) for w in maze.inner_walls}
    for u, neighbors in maze.adj.items():
        for v in neighbors:
            assert abs(maze.bfs_dist[u] - maze.bfs_dist[v]) <= 1
            assert abs(u[0] - v[0]) + abs(u[1] - v[1]) == 1
            c1, r1 = min(u, v)
            c2, r2 = max(u, v)
            if r1 == r2:
                wall_coord = ((c1 + 1) * 100.0, r1 * 100.0, (c1 + 1) * 100.0, (r1 + 1) * 100.0)
            else:
                wall_coord = (c1 * 100.0, (r1 + 1) * 100.0, (c1 + 1) * 100.0, (r1 + 1) * 100.0)
            assert wall_coord not in inner_seg_coords


# ---------------------------------------------------------------------------
# 4. Tank Kinematics & Wall Sliding
# ---------------------------------------------------------------------------


def test_tank_kinematics_speeds_and_angle_wrapping() -> None:
    dt = 1.0 / 60.0
    x, y, ang = step_tank_kinematics(200.0, 200.0, 0.0, move=1, turn=0, walls=[], arena_width=700.0, arena_height=500.0, dt=dt)
    assert math.isclose(x, 200.0 + 150.0 * dt, rel_tol=1e-9)
    assert math.isclose(y, 200.0, abs_tol=1e-9)
    assert ang == 0.0

    bx, by, _ = step_tank_kinematics(200.0, 200.0, math.pi / 2.0, move=-1, turn=0, walls=[], arena_width=700.0, arena_height=500.0, dt=dt)
    assert math.isclose(bx, 200.0, abs_tol=1e-9)
    assert math.isclose(by, 200.0 - 100.0 * dt, rel_tol=1e-9)

    _, _, wrapped = step_tank_kinematics(200.0, 200.0, 0.01, move=0, turn=-1, walls=[], arena_width=700.0, arena_height=500.0, dt=dt)
    assert 0.0 <= wrapped < math.tau
    assert math.isclose(wrapped, (0.01 - 3.4 * dt) % math.tau, rel_tol=1e-9)


def test_tank_wall_stop_and_diagonal_sliding() -> None:
    dt = 1.0 / 60.0
    wall = WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=200.0, is_inner=True)

    # Head-on collision stops cleanly at 100 - 14 = 86
    x, y, _ = step_tank_kinematics(85.5, 100.0, 0.0, move=1, turn=0, walls=[wall], arena_width=700.0, arena_height=500.0, dt=dt)
    assert math.isclose(x, 86.0, abs_tol=1e-9)
    assert math.isclose(y, 100.0, abs_tol=1e-9)

    # Diagonal push preserves +Y tangential slide while clamping X at 86
    dx, dy, _ = step_tank_kinematics(86.0, 100.0, math.pi / 4.0, move=1, turn=0, walls=[wall], arena_width=700.0, arena_height=500.0, dt=dt)
    assert math.isclose(dx, 86.0, abs_tol=1e-9)
    assert dy > 100.0


def test_tank_protruding_endpoint_and_collinear_seam() -> None:
    dt = 1.0 / 60.0
    tip_wall = WallSegment(x1=100.0, y1=100.0, x2=100.0, y2=200.0, is_inner=True)
    x, y = 89.0, 91.0
    for _ in range(30):
        x, y, _ = step_tank_kinematics(x, y, 0.0, move=1, turn=0, walls=[tip_wall], arena_width=700.0, arena_height=500.0, dt=dt)
        dist = math.hypot(x - 100.0, y - max(100.0, min(200.0, y)))
        assert dist >= 14.0 - 1e-6
    # Slides past the exposed tip y < 100 into x > 100
    assert x > 100.0

    # Collinear seam at (100, 100)
    seam_walls = [
        WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=100.0, is_inner=True),
        WallSegment(x1=100.0, y1=100.0, x2=100.0, y2=200.0, is_inner=True),
    ]
    sx, sy = 86.0, 95.0
    for _ in range(15):
        sx, sy, _ = step_tank_kinematics(sx, sy, math.pi / 2.0, move=1, turn=0, walls=seam_walls, arena_width=700.0, arena_height=500.0, dt=dt)
        assert math.isclose(sx, 86.0, abs_tol=1e-6)
    assert sy > 105.0


def test_tank_corner_settling_and_arena_clamping() -> None:
    dt = 1.0 / 60.0
    corner_walls = [
        WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=100.0, is_inner=True),
        WallSegment(x1=0.0, y1=100.0, x2=100.0, y2=100.0, is_inner=True),
    ]
    x, y = 82.0, 82.0
    for _ in range(20):
        x, y, _ = step_tank_kinematics(x, y, math.pi / 4.0, move=1, turn=0, walls=corner_walls, arena_width=700.0, arena_height=500.0, dt=dt)
    assert math.isclose(x, 86.0, abs_tol=1e-6)
    assert math.isclose(y, 86.0, abs_tol=1e-6)

    cx, cy, _ = step_tank_kinematics(5.0, 5.0, math.pi, move=1, turn=0, walls=[], arena_width=700.0, arena_height=500.0, dt=dt)
    assert math.isclose(cx, 14.0, abs_tol=1e-9)
    assert math.isclose(cy, 14.0, abs_tol=1e-9)


def test_tank_zero_distance_on_wall_ejection() -> None:
    from tank_arena.core.geometry import resolve_circle_walls

    wall = WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=200.0, is_inner=True)
    nx, ny = resolve_circle_walls(100.0, 50.0, 90.0, 50.0, 14.0, [wall], 700.0, 500.0)
    assert not math.isnan(nx) and not math.isnan(ny)
    assert math.isclose(nx, 86.0, abs_tol=1e-6)
    assert math.isclose(ny, 50.0, abs_tol=1e-6)


# ---------------------------------------------------------------------------
# 5. Swept Segment CCD & Muzzle-to-Center CCD
# ---------------------------------------------------------------------------


def test_bullet_specular_reflection_axis_and_diagonal() -> None:
    wall = WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=200.0, is_inner=True)
    # 45-degree approach toward vertical wall x=100
    res = step_bullet_ccd(95.0, 50.0, 200.0, 200.0, bounces_left=6, walls=[wall], dt=0.1)
    assert res.bounces_this_step == 1
    assert res.bounces_left == 5
    assert res.vx < 0.0 and math.isclose(res.vx, -200.0, abs_tol=1e-6)
    assert math.isclose(res.vy, 200.0, abs_tol=1e-6)
    assert res.x < 100.0


def test_bullet_high_speed_multi_bounce_no_tunneling() -> None:
    box_walls = [
        WallSegment(x1=0.0, y1=0.0, x2=100.0, y2=0.0),
        WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=100.0),
        WallSegment(x1=0.0, y1=100.0, x2=100.0, y2=100.0),
        WallSegment(x1=0.0, y1=0.0, x2=0.0, y2=100.0),
    ]
    x, y, vx, vy = 50.0, 50.0, 2000.0, 1300.0
    bounces_left = 1000
    for _ in range(60):
        res = step_bullet_ccd(x, y, vx, vy, bounces_left=bounces_left, walls=box_walls, dt=1.0 / 60.0)
        assert not res.destroyed_by_bounce_limit
        assert 0.0 <= res.x <= 100.0
        assert 0.0 <= res.y <= 100.0
        x, y, vx, vy, bounces_left = res.x, res.y, res.vx, res.vy, res.bounces_left


def test_bullet_exact_corner_vertex_reflection() -> None:
    corner_walls = [
        WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=100.0, is_inner=True),
        WallSegment(x1=0.0, y1=100.0, x2=100.0, y2=100.0, is_inner=True),
    ]
    res = step_bullet_ccd(90.0, 90.0, 200.0, 200.0, bounces_left=6, walls=corner_walls, dt=0.1)
    assert res.bounces_this_step == 1
    assert res.bounces_left == 5
    assert math.isclose(res.vx, -200.0, abs_tol=1e-6)
    assert math.isclose(res.vy, -200.0, abs_tol=1e-6)
    assert res.x < 100.0 and res.y < 100.0


def test_bullet_bounce_limit_exhaustion() -> None:
    box_walls = [
        WallSegment(x1=0.0, y1=0.0, x2=100.0, y2=0.0),
        WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=100.0),
        WallSegment(x1=0.0, y1=100.0, x2=100.0, y2=100.0),
        WallSegment(x1=0.0, y1=0.0, x2=0.0, y2=100.0),
    ]
    x, y, vx, vy = 50.0, 50.0, 500.0, 0.0
    bounces_left = 6
    total_bounces = 0
    destroyed = False
    for _ in range(120):
        res = step_bullet_ccd(x, y, vx, vy, bounces_left=bounces_left, walls=box_walls, dt=1.0 / 60.0)
        total_bounces += res.bounces_this_step
        if res.destroyed_by_bounce_limit:
            destroyed = True
            break
        x, y, vx, vy, bounces_left = res.x, res.y, res.vx, res.vy, res.bounces_left
    assert destroyed is True
    assert total_bounces == 6
    assert bounces_left == 0


def test_bullet_wall_vs_tank_occlusion_and_post_bounce_hit() -> None:
    wall = WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=200.0, is_inner=True)
    # Tank hugging far side of wall at x=114 must NOT be hit through wall at x=100
    blocked_target = CircleTarget(target_id="behind", x=114.0, y=50.0, radius=14.0)
    res = step_bullet_ccd(90.0, 50.0, 300.0, 0.0, bounces_left=6, walls=[wall], dt=0.1, targets=[blocked_target])
    assert res.hit_target_id is None
    assert res.bounces_this_step == 1
    assert res.x < 100.0

    # Post-bounce hit on a tank in front of the wall succeeds
    front_target = CircleTarget(target_id="front", x=70.0, y=50.0, radius=14.0)
    res2 = step_bullet_ccd(95.0, 50.0, 300.0, 0.0, bounces_left=6, walls=[wall], dt=0.1, targets=[front_target])
    assert res2.bounces_this_step == 1
    assert res2.hit_target_id == "front"


def test_muzzle_to_center_ccd_prevents_wall_tunneling() -> None:
    wall = WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=200.0, is_inner=True)
    spawn = trace_muzzle_spawn(
        tank_x=86.0,
        tank_y=50.0,
        angle=0.0,
        barrel_length=20.0,
        bullet_speed=260.0,
        max_bounces=6,
        walls=[wall],
    )
    assert not spawn.destroyed
    assert spawn.bounce_count == 1
    assert spawn.bounces_left == 5
    assert spawn.x < 100.0
    assert math.isclose(spawn.x, 94.0, abs_tol=1e-2)
    assert math.isclose(spawn.vx, -260.0, abs_tol=1e-6)


# ---------------------------------------------------------------------------
# 6. Multi-Bounce Laser Raycast
# ---------------------------------------------------------------------------


def test_laser_multi_bounce_polyline_and_max_bounces() -> None:
    box_walls = [
        WallSegment(x1=0.0, y1=0.0, x2=200.0, y2=0.0),
        WallSegment(x1=200.0, y1=0.0, x2=200.0, y2=200.0),
        WallSegment(x1=0.0, y1=200.0, x2=200.0, y2=200.0),
        WallSegment(x1=0.0, y1=0.0, x2=0.0, y2=200.0),
    ]
    res = trace_laser_beam(100.0, 50.0, angle=0.35, walls=box_walls, max_length=5000.0, max_bounces=5)
    assert res.bounces_used == 5
    assert len(res.points) == 7  # origin + 6 segment endpoints


def test_laser_max_length_truncation() -> None:
    box_walls = [
        WallSegment(x1=0.0, y1=0.0, x2=300.0, y2=0.0),
        WallSegment(x1=300.0, y1=0.0, x2=300.0, y2=300.0),
        WallSegment(x1=0.0, y1=300.0, x2=300.0, y2=300.0),
        WallSegment(x1=0.0, y1=0.0, x2=0.0, y2=300.0),
    ]
    res = trace_laser_beam(50.0, 50.0, angle=0.25, walls=box_walls, max_length=1200.0, max_bounces=10)
    assert math.isclose(res.total_length, 1200.0, abs_tol=1e-3)


def test_laser_piercing_and_wall_occlusion() -> None:
    wall = WallSegment(x1=200.0, y1=0.0, x2=200.0, y2=200.0, is_inner=True)
    targets = [
        CircleTarget(target_id="t1", x=100.0, y=50.0, radius=14.0),
        CircleTarget(target_id="t2", x=150.0, y=50.0, radius=14.0),
        CircleTarget(target_id="behind", x=214.0, y=50.0, radius=14.0),
        CircleTarget(target_id="after_bounce", x=30.0, y=50.0, radius=14.0),
    ]
    # Laser starts at (50, 50) going +X, pierces t1 & t2, hits wall at x=200 (ignoring behind),
    # reflects -X and hits t2, t1, and after_bounce (at x=30 behind origin).
    res = trace_laser_beam(50.0, 50.0, angle=0.0, walls=[wall], targets=targets, max_length=600.0, max_bounces=5)
    hit_ids = [h.target_id for h in res.hits]
    assert "behind" not in hit_ids
    assert hit_ids[:2] == ["t1", "t2"]
    assert "after_bounce" in hit_ids
    assert any(h.target_id == "after_bounce" and h.segment_index == 1 for h in res.hits)


def test_laser_corner_vertex_reflection() -> None:
    corner_walls = [
        WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=100.0, is_inner=True),
        WallSegment(x1=0.0, y1=100.0, x2=100.0, y2=100.0, is_inner=True),
    ]
    res = trace_laser_beam(50.0, 50.0, angle=math.pi / 4.0, walls=corner_walls, max_length=200.0, max_bounces=5)
    assert res.bounces_used == 1
    assert len(res.points) == 3
    assert math.isclose(res.points[1][0], 100.0, abs_tol=1e-5)
    assert math.isclose(res.points[1][1], 100.0, abs_tol=1e-5)
    assert res.points[2][0] < 100.0 and res.points[2][1] < 100.0


# ---------------------------------------------------------------------------
# 7. T-Junction Specular Reflection & Robustness Regressions
# ---------------------------------------------------------------------------


def test_t_junction_flat_side_vertical_and_horizontal_reflection() -> None:
    # Vertical flat wall x=100 with hidden stem on far side (x >= 100)
    v_walls = [
        WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=100.0, is_inner=True),
        WallSegment(x1=100.0, y1=100.0, x2=100.0, y2=200.0, is_inner=True),
        WallSegment(x1=100.0, y1=100.0, x2=200.0, y2=100.0, is_inner=True),
    ]
    for offset in (-1e-5, -1e-6, -1e-7, 0.0, 1e-7):
        res_b = step_bullet_ccd(
            90.0, 90.0 + offset, 200.0, 200.0, bounces_left=6, walls=v_walls, dt=0.1
        )
        assert res_b.bounces_this_step == 1
        assert math.isclose(res_b.vx, -200.0, abs_tol=1e-6)
        assert math.isclose(res_b.vy, 200.0, abs_tol=1e-6)
        assert res_b.x < 100.0 and res_b.y > 100.0

        res_l = trace_laser_beam(
            50.0, 50.0 + offset, math.pi / 4.0, walls=v_walls, max_length=300.0, max_bounces=5
        )
        assert res_l.bounces_used >= 1
        assert math.isclose(res_l.points[1][0], 100.0, abs_tol=1e-4)
        assert math.isclose(res_l.points[1][1], 100.0, abs_tol=1e-4)
        assert res_l.points[2][0] < 100.0 and res_l.points[2][1] > 150.0

    # Horizontal flat wall y=100 with hidden stem on far side (y >= 100)
    h_walls = [
        WallSegment(x1=0.0, y1=100.0, x2=100.0, y2=100.0, is_inner=True),
        WallSegment(x1=100.0, y1=100.0, x2=200.0, y2=100.0, is_inner=True),
        WallSegment(x1=100.0, y1=100.0, x2=100.0, y2=200.0, is_inner=True),
    ]
    for offset in (-1e-5, -1e-6, -1e-7, 0.0, 1e-7):
        res_b = step_bullet_ccd(
            90.0 + offset, 90.0, 200.0, 200.0, bounces_left=6, walls=h_walls, dt=0.1
        )
        assert res_b.bounces_this_step == 1
        assert math.isclose(res_b.vx, 200.0, abs_tol=1e-6)
        assert math.isclose(res_b.vy, -200.0, abs_tol=1e-6)
        assert res_b.x > 100.0 and res_b.y < 100.0

        res_l = trace_laser_beam(
            50.0 + offset, 50.0, math.pi / 4.0, walls=h_walls, max_length=300.0, max_bounces=5
        )
        assert res_l.bounces_used >= 1
        assert res_l.points[2][0] > 150.0 and res_l.points[2][1] < 100.0


def test_real_maze_seed6_t_junction_specular_reflection() -> None:
    maze = generate_maze(7, 5, loop_ratio=0.28, seed=6)
    walls = list(maze.walls)

    res_l = trace_laser_beam(
        50.0, 250.0, math.pi / 4.0, walls=walls, max_length=300.0, max_bounces=2
    )
    assert math.isclose(res_l.points[1][0], 100.0, abs_tol=1e-4)
    assert math.isclose(res_l.points[1][1], 300.0, abs_tol=1e-4)
    assert math.isclose(res_l.points[2][0], 0.0, abs_tol=1e-3)
    assert math.isclose(res_l.points[2][1], 400.0, abs_tol=1e-3)

    res_b = step_bullet_ccd(
        90.0, 290.0, 200.0, 200.0, bounces_left=6, walls=walls, dt=0.1
    )
    assert res_b.bounces_this_step == 1
    assert math.isclose(res_b.vx, -200.0, abs_tol=1e-6)
    assert math.isclose(res_b.vy, 200.0, abs_tol=1e-6)


def test_cross_junction_and_stem_side_t_junction_corner_reflection() -> None:
    cross_walls = [
        WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=100.0, is_inner=True),
        WallSegment(x1=100.0, y1=100.0, x2=100.0, y2=200.0, is_inner=True),
        WallSegment(x1=0.0, y1=100.0, x2=100.0, y2=100.0, is_inner=True),
        WallSegment(x1=100.0, y1=100.0, x2=200.0, y2=100.0, is_inner=True),
    ]
    res_cross_b = step_bullet_ccd(
        90.0, 90.0, 200.0, 200.0, bounces_left=6, walls=cross_walls, dt=0.1
    )
    assert res_cross_b.bounces_this_step == 1
    assert math.isclose(res_cross_b.vx, -200.0, abs_tol=1e-6)
    assert math.isclose(res_cross_b.vy, -200.0, abs_tol=1e-6)

    res_cross_l = trace_laser_beam(
        50.0, 50.0, math.pi / 4.0, walls=cross_walls, max_length=200.0, max_bounces=2
    )
    assert res_cross_l.bounces_used == 1
    assert res_cross_l.points[2][0] < 100.0 and res_cross_l.points[2][1] < 100.0

    # Stem-side T-junction corner: stem is in front of flat wall, so both reflect (-vx, -vy)
    t_walls = [
        WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=100.0, is_inner=True),
        WallSegment(x1=100.0, y1=100.0, x2=100.0, y2=200.0, is_inner=True),
        WallSegment(x1=100.0, y1=100.0, x2=200.0, y2=100.0, is_inner=True),
    ]
    res_stem_b = step_bullet_ccd(
        110.0, 90.0, -200.0, 200.0, bounces_left=6, walls=t_walls, dt=0.1
    )
    assert res_stem_b.bounces_this_step == 1
    assert math.isclose(res_stem_b.vx, 200.0, abs_tol=1e-6)
    assert math.isclose(res_stem_b.vy, -200.0, abs_tol=1e-6)

    res_stem_l = trace_laser_beam(
        150.0, 50.0, 3.0 * math.pi / 4.0, walls=t_walls, max_length=200.0, max_bounces=2
    )
    assert res_stem_l.bounces_used == 1
    assert res_stem_l.points[2][0] > 100.0 and res_stem_l.points[2][1] < 100.0


def test_grazing_seam_and_outer_corner_reflection() -> None:
    seam_walls = [
        WallSegment(x1=0.0, y1=100.0, x2=100.0, y2=100.0, is_inner=True),
        WallSegment(x1=100.0, y1=100.0, x2=200.0, y2=100.0, is_inner=True),
    ]
    for ang in (1e-5, 1e-7):
        y0 = 100.0 - 50.0 * math.tan(ang)
        res_l = trace_laser_beam(50.0, y0, ang, walls=seam_walls, max_length=200.0, max_bounces=2)
        assert res_l.bounces_used == 1
        assert res_l.points[-1][1] < 100.0

    # Convex outer 90-degree corner still reflects (-vx, -vy)
    outer_corner = [
        WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=100.0, is_inner=True),
        WallSegment(x1=0.0, y1=100.0, x2=100.0, y2=100.0, is_inner=True),
    ]
    res_outer = step_bullet_ccd(
        110.0, 110.0, -200.0, -200.0, bounces_left=6, walls=outer_corner, dt=0.1
    )
    assert res_outer.bounces_this_step == 1
    assert math.isclose(res_outer.vx, 200.0, abs_tol=1e-6)
    assert math.isclose(res_outer.vy, 200.0, abs_tol=1e-6)


def test_maze_validation_and_config_consistency() -> None:
    for bad_ratio in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            generate_maze(7, 5, loop_ratio=bad_ratio, seed=0)

    mc = MazeConfig(map_size="small")
    assert resolve_maze_dimensions(mc) == (10, 7)
    mc.cols = 11
    assert resolve_maze_dimensions(mc) == (11, 7)


def test_bullet_target_filter_receives_exact_substep_hit_time() -> None:
    observed_times: list[float] = []
    target = CircleTarget(target_id="t1", x=60.0, y=50.0, radius=10.0)

    def _filter(target_id: str, bounces_so_far: int, hit_time: float) -> bool:
        observed_times.append(hit_time)
        return hit_time >= 0.05

    # Bullet at x=20 moving +200 px/s reaches x=50 (target edge) at t=0.15 > 0.05
    res = step_bullet_ccd(
        20.0,
        50.0,
        200.0,
        0.0,
        bounces_left=6,
        walls=[],
        dt=0.2,
        targets=[target],
        bullet_radius=0.0,
        target_filter=_filter,
    )
    assert res.hit_target_id == "t1"
    assert len(observed_times) == 1
    assert math.isclose(observed_times[0], 0.15, abs_tol=1e-9)


# ---------------------------------------------------------------------------
# 8. Tank-to-Tank Non-Pushing Collision & SDK Physics 1:1 Equivalence
# ---------------------------------------------------------------------------


def test_tank_to_tank_head_on_and_glancing_non_pushing_collision() -> None:
    dt = 1.0 / 60.0
    other = CircleTarget(target_id="t2", x=130.0, y=100.0, radius=14.0)

    # Head-on approach stops cleanly at 130 - 28 = 102 without modifying obstacle
    x, y = 100.0, 100.0
    for _ in range(15):
        x, y, _ = step_tank_kinematics(
            x, y, 0.0, move=1, turn=0, walls=[], arena_width=700.0, arena_height=500.0, dt=dt, obstacles=[other]
        )
    assert math.isclose(x, 102.0, abs_tol=1e-6)
    assert math.isclose(y, 100.0, abs_tol=1e-6)
    assert (other.x, other.y) == (130.0, 100.0)

    # Glancing approach off-center slides around obstacle hull while keeping distance >= 28
    gx, gy = 100.0, 90.0
    for _ in range(25):
        gx, gy, _ = step_tank_kinematics(
            gx, gy, 0.0, move=1, turn=0, walls=[], arena_width=700.0, arena_height=500.0, dt=dt, obstacles=[other]
        )
        assert math.hypot(gx - other.x, gy - other.y) >= 28.0 - 1e-5
    assert gy < 90.0


def test_tank_to_tank_wedge_guard_prevents_wall_squeeze_clipping() -> None:
    dt = 1.0 / 60.0
    # Top wall y=0, bottom horizontal wall y=50 (channel height 50 < 2*28=56; tank at y=25 blocks channel)
    corridor = [
        WallSegment(x1=0.0, y1=0.0, x2=300.0, y2=0.0, is_inner=False),
        WallSegment(x1=0.0, y1=50.0, x2=300.0, y2=50.0, is_inner=True),
    ]
    blocker = CircleTarget(target_id="blocker", x=128.0, y=25.0, radius=14.0)

    # Moving tank at (100, 25) trying to force past blocker inside narrow 50px corridor
    x, y = 100.0, 25.0
    for _ in range(30):
        x, y, _ = step_tank_kinematics(
            x, y, 0.0, move=1, turn=0, walls=corridor, arena_width=300.0, arena_height=200.0, dt=dt, obstacles=[blocker]
        )
        assert 14.0 - 1e-5 <= y <= 36.0 + 1e-5
        assert math.hypot(x - blocker.x, y - blocker.y) >= 28.0 - 1e-4
    assert x <= 100.01


def test_engine_tank_collision_mutual_no_push_and_dead_tank_passthrough() -> None:
    from tank_arena.core.config import ParticipantConfig
    from tank_arena.core.engine import SimulationEngine
    from tank_arena.sdk import Action

    cfg = MatchConfig(
        participants=[
            ParticipantConfig(id="p1", name="P1", role="bot"),
            ParticipantConfig(id="p2", name="P2", role="bot"),
            ParticipantConfig(id="p3", name="P3", role="bot"),
        ]
    )
    eng = SimulationEngine(cfg, seed=1)
    eng.world.walls = []  # Clear inner walls for deterministic open-space collision check

    t1 = eng.world.tanks["p1"]
    t2 = eng.world.tanks["p2"]
    t3 = eng.world.tanks["p3"]
    t1.x, t1.y, t1.angle = 200.0, 200.0, 0.0
    t2.x, t2.y, t2.angle = 230.0, 200.0, math.pi
    t3.x, t3.y, t3.angle = 600.0, 400.0, 0.0

    # Stationary t2 must NOT be pushed when t1 drives into it
    for _ in range(20):
        eng.step({"p1": Action(move=1, turn=0, fire=False), "p2": Action()})
    assert math.isclose(t2.x, 230.0, abs_tol=1e-9)
    assert math.isclose(t2.y, 200.0, abs_tol=1e-9)
    assert math.isclose(t1.x, 202.0, abs_tol=1e-6)

    # Mutual head-on drive: neither overlaps nor pushes past the other
    for _ in range(20):
        eng.step({"p1": Action(move=1, turn=0, fire=False), "p2": Action(move=1, turn=0, fire=False)})
    assert math.hypot(t1.x - t2.x, t1.y - t2.y) >= 28.0 - 1e-5
    assert t1.x < t2.x

    # Dead tank no longer blocks movement
    t2.alive = False
    for _ in range(30):
        eng.step({"p1": Action(move=1, turn=0, fire=False)})
    assert t1.x > t2.x


def test_sdk_physics_1to1_identity_with_core_geometry() -> None:
    from tank_arena.core import geometry as core_geom
    from tank_arena.sdk import physics as sdk_phys

    for sym in (
        "CircleTarget",
        "BulletStepResult",
        "MuzzleSpawnResult",
        "LaserTargetHit",
        "LaserTraceResult",
        "closest_point_on_segment",
        "resolve_circle_walls",
        "step_tank_kinematics",
        "segment_intersection",
        "segment_circle_intersection",
        "step_bullet_ccd",
        "trace_muzzle_spawn",
        "trace_laser_beam",
        "can_bullet_hit_target",
        "can_laser_hit_target",
        "is_within_pickup_radius",
        "world_to_cell",
        "cell_center",
    ):
        assert getattr(core_geom, sym) is getattr(sdk_phys, sym)

    assert sdk_phys.can_bullet_hit_target("p1", "p1", bounces_made=0, age=0.05) is False
    assert sdk_phys.can_bullet_hit_target("p1", "p1", bounces_made=1, age=0.05) is True
    assert sdk_phys.can_bullet_hit_target("p1", "p1", bounces_made=0, age=0.20) is True
    assert sdk_phys.can_bullet_hit_target("p1", "p1", bounces_made=1, age=0.20, self_damage_enabled=False) is False
    assert sdk_phys.can_laser_hit_target("p1", "p1", segment_index=0) is False
    assert sdk_phys.can_laser_hit_target("p1", "p1", segment_index=1) is True
    assert sdk_phys.can_laser_hit_target("p1", "p1", segment_index=1, self_damage_enabled=False) is False
    assert sdk_phys.is_within_pickup_radius(0.0, 0.0, 24.0, 0.0, 24.0) is True
    assert sdk_phys.is_within_pickup_radius(0.0, 0.0, 24.1, 0.0, 24.0) is False
    assert sdk_phys.world_to_cell(150.0, 250.0, 7, 5, 100.0) == (1, 2)
    assert sdk_phys.cell_center(1, 2, 100.0) == (150.0, 250.0)

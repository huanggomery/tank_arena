from __future__ import annotations

import ast
from collections import deque
import math
from pathlib import Path

import pytest
from pydantic import ValidationError

from tank_arena.core.config import (
    LaserConfig,
    MatchConfig,
    MazeConfig,
    ModeConfig,
    ParticipantConfig,
    PhysicsConfig,
    PowerUpConfig,
    ShieldConfig,
    ShotgunConfig,
)
from tank_arena.core.engine import SimulationEngine
from tank_arena.core.types import PowerUpPickup
from tank_arena.sdk import Action


def _two_player_config(**overrides) -> MatchConfig:
    base = {
        "participants": [
            ParticipantConfig(id="p1", name="P1", role="bot", color="#dc2626"),
            ParticipantConfig(id="p2", name="P2", role="bot", color="#2563eb"),
        ]
    }
    base.update(overrides)
    return MatchConfig(**base)


def test_core_zero_forbidden_imports() -> None:
    forbidden = {"fastapi", "uvicorn", "starlette", "websockets", "asyncio", "time"}
    core_dir = Path(__file__).resolve().parents[1] / "tank_arena" / "core"
    for py_file in core_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    assert root not in forbidden, f"{py_file.name} imports forbidden module {root}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                assert root not in forbidden, f"{py_file.name} imports forbidden module {root}"


def test_deterministic_replay_identical_state() -> None:
    cfg = _two_player_config(powerups=PowerUpConfig(enabled=True))
    e1 = SimulationEngine(cfg, seed=12345)
    e2 = SimulationEngine(cfg, seed=12345)

    for tick in range(180):
        acts = {
            "p1": Action(move=1, turn=1 if tick % 20 < 10 else -1, fire=(tick % 15 == 0)),
            "p2": Action(move=-1 if tick % 30 < 5 else 1, turn=-1, fire=(tick % 18 == 0)),
        }
        r1 = e1.step(acts)
        r2 = e2.step(acts)
        assert r1.state_snapshot == r2.state_snapshot


def test_ammo_cooldown_and_background_refill() -> None:
    cfg = _two_player_config(
        physics=PhysicsConfig(max_ammo=5, fire_cooldown=0.2, ammo_refill_interval=1.2),
        powerups=PowerUpConfig(enabled=False),
    )
    eng = SimulationEngine(cfg, seed=7)
    t1 = eng.world.tanks["p1"]
    assert t1.ammo == 5

    # Fire 1 shot
    eng.step({"p1": Action(fire=True), "p2": Action()})
    assert t1.ammo == 4

    # Immediate next tick should be blocked by 0.2s cooldown
    eng.step({"p1": Action(fire=True), "p2": Action()})
    assert t1.ammo == 4

    # Advance 1.2s (72 ticks) -> 1 ammo refilled back to 5
    for _ in range(72):
        eng.step({"p1": Action(), "p2": Action()})
    assert t1.ammo == 5


def test_multi_hp_hit_flash_and_kill_attribution() -> None:
    cfg = _two_player_config(
        physics=PhysicsConfig(tank_max_hp=3, hit_flash_duration=0.12),
        powerups=PowerUpConfig(enabled=False),
    )
    eng = SimulationEngine(cfg, seed=1)
    p1 = eng.world.tanks["p1"]
    p2 = eng.world.tanks["p2"]
    # Place facing each other in open center of same cell
    p1.x, p1.y, p1.angle = 50.0, 50.0, 0.0
    p2.x, p2.y, p2.angle = 85.0, 50.0, 3.14

    eng.apply_damage(p2, attacker_id="p1", amount=1, source="bullet", cause="direct_hit")
    assert p2.hp == 2
    assert p2.alive
    assert p2.hit_flash_timer == 0.12

    eng.apply_damage(p2, attacker_id="p1", amount=2, source="bullet", cause="direct_hit")
    assert p2.hp == 0
    assert not p2.alive
    assert p1.kills == 1


def test_powerups_inventory_shotgun_shield_laser_and_activation() -> None:
    cfg = _two_player_config(
        physics=PhysicsConfig(tank_max_hp=2, max_ammo=7, self_damage_enabled=False),
        powerups=PowerUpConfig(
            enabled=True,
            inventory_ttl=20.0,
            shotgun=ShotgunConfig(enabled=True, duration=5.0, pellet_count=3, spread_angle_deg=24.0),
            shield=ShieldConfig(enabled=True, duration=5.0, max_hits=1),
            laser=LaserConfig(enabled=True, charges=1, max_length_cells=12.0, max_bounces=5, charge_duration=0.15),
        ),
    )
    eng = SimulationEngine(cfg, seed=10)
    p1 = eng.world.tanks["p1"]
    p2 = eng.world.tanks["p2"]

    # 1. Pickup stores item in 1-slot inventory WITHOUT activating immediately
    eng.world.powerups.append(PowerUpPickup(id="pu1", item_type="shotgun", slot="weapon", x=p1.x, y=p1.y))
    eng.step({"p1": Action(), "p2": Action()})
    assert p1.held_item is not None and p1.held_item.id == "shotgun"
    assert abs(p1.held_item.remaining_time - 20.0) < 0.05
    assert p1.active_weapon is None

    # 2. Picking up a new item replaces the existing held item and resets TTL
    eng.world.powerups.append(PowerUpPickup(id="pu2", item_type="shield", slot="buff", x=p1.x, y=p1.y))
    eng.step({"p1": Action(), "p2": Action()})
    assert p1.held_item is not None and p1.held_item.id == "shield"
    assert not any(b.id == "shield" for b in p1.buffs)

    # 3. Activating shield via use_item creates a 5s 1-hit shield (does NOT block poison)
    res_sh = eng.step({"p1": Action(use_item=True), "p2": Action()})
    assert p1.held_item is None
    assert any(ev["type"] == "powerup_activated" and ev["item_type"] == "shield" for ev in res_sh.events)
    assert any(b.id == "shield" and b.stacks == 1 for b in p1.buffs)

    # Poison bypasses shield
    eng.apply_damage(p1, attacker_id=None, amount=1, source="poison", cause="poison")
    assert p1.hp == 1
    assert any(b.id == "shield" and b.stacks == 1 for b in p1.buffs)

    # Single bullet hit is blocked and breaks the 1-hit shield
    eng.apply_damage(p1, attacker_id="p2", amount=1, source="bullet", cause="direct_hit")
    assert p1.hp == 1
    assert not any(b.id == "shield" for b in p1.buffs)

    # 4. Held item expires after 20s if unused
    eng.world.powerups.append(PowerUpPickup(id="pu_ttl", item_type="shotgun", slot="weapon", x=p1.x, y=p1.y))
    eng.step({"p1": Action(), "p2": Action()})
    assert p1.held_item is not None and p1.held_item.id == "shotgun"
    for _ in range(20 * 60 + 2):
        eng.step({"p1": Action(), "p2": Action()})
    assert p1.held_item is None

    # 5. Shotgun activation -> 5s duration, 1 ammo fires 3 fan-spread pellets
    eng.world.walls = [w for w in eng.world.walls if not w.is_inner]
    p1.x, p1.y, p1.angle, p1.speed = 200.0, 200.0, 0.0, 0.0
    p2.x, p2.y, p2.hp = 600.0, 500.0, 2
    eng.world.powerups.append(PowerUpPickup(id="pu_sg", item_type="shotgun", slot="weapon", x=p1.x, y=p1.y))
    eng.step({"p1": Action(), "p2": Action()})
    eng.step({"p1": Action(use_item=True), "p2": Action()})
    assert p1.held_item is None
    assert p1.active_weapon is not None and p1.active_weapon.id == "shotgun"

    eng.world.bullets.clear()
    ammo_before = p1.ammo
    eng.step({"p1": Action(fire=True), "p2": Action()})
    assert p1.ammo == ammo_before - 1
    p1_bullets = [b for b in eng.world.bullets if b.owner_id == "p1"]
    assert len(p1_bullets) == 3
    angles = sorted(math.atan2(b.vy, b.vx) for b in p1_bullets)
    assert abs(angles[0] - math.radians(-12.0)) < 1e-3
    assert abs(angles[1] - 0.0) < 1e-3
    assert abs(angles[2] - math.radians(12.0)) < 1e-3

    # Shotgun expires after 5s
    for _ in range(5 * 60 + 2):
        eng.step({"p1": Action(), "p2": Action()})
    assert p1.active_weapon is None

    # 6. Laser activation via use_item immediately charges for 0.15s (9 ticks) locking movement, then auto-fires
    p1.x, p1.y, p1.angle, p1.speed = 100.0, 200.0, 0.0, 0.0
    p2.x, p2.y, p2.hp = 350.0, 200.0, 2
    eng.world.powerups.append(PowerUpPickup(id="pu4", item_type="laser", slot="weapon", x=p1.x, y=p1.y))
    eng.step({"p1": Action(), "p2": Action()})
    assert p1.held_item is not None and p1.held_item.id == "laser"

    res = eng.step({"p1": Action(move=1, turn=1, use_item=True), "p2": Action()})
    assert p1.held_item is None
    assert any(ev["type"] == "laser_charging" for ev in res.events)
    assert not any(ev["type"] == "laser_fired" for ev in res.events)
    assert p1.x == 100.0 and p1.y == 200.0 and p1.angle == 0.0
    assert p2.hp == 2
    p1_snap = next(t for t in res.state_snapshot["tanks"] if t["id"] == "p1")
    assert p1_snap["active_weapon"]["charge_timer"] == 0.15
    assert len(p1_snap["active_weapon"]["aim_points"]) >= 2

    # During 0.15s (9 ticks) charge, p1 cannot move or turn; fires on the 9th tick
    for _ in range(8):
        step_res = eng.step({"p1": Action(move=1, turn=1), "p2": Action()})
        assert p1.x == 100.0 and p1.y == 200.0 and p1.angle == 0.0
        assert not any(ev["type"] == "laser_fired" for ev in step_res.events)
    fired_res = eng.step({"p1": Action(move=1, turn=1), "p2": Action()})
    assert any(ev["type"] == "laser_fired" for ev in fired_res.events)
    assert p2.hp == 1
    assert p1.active_weapon is None

    # 7. If killed during laser charge, the laser does NOT fire
    eng.world.powerups.append(PowerUpPickup(id="pu5", item_type="laser", slot="weapon", x=p1.x, y=p1.y))
    eng.step({"p1": Action(), "p2": Action()})
    res_c = eng.step({"p1": Action(use_item=True), "p2": Action()})
    assert any(ev["type"] == "laser_charging" for ev in res_c.events)
    for _ in range(3):
        eng.step({"p1": Action(), "p2": Action()})
    eng.apply_damage(p1, attacker_id="p2", amount=p1.hp, source="bullet", cause="direct_hit")
    assert not p1.alive
    assert p1.active_weapon is None
    assert p1.held_item is None
    for _ in range(15):
        post = eng.step({"p1": Action(), "p2": Action()})
        assert not any(ev["type"] == "laser_fired" for ev in post.events)
    assert p2.hp == 1


def test_laser_zero_charge_duration_fires_immediately() -> None:
    cfg = _two_player_config(
        physics=PhysicsConfig(tank_max_hp=2),
        powerups=PowerUpConfig(enabled=True, laser=LaserConfig(charge_duration=0.0)),
    )
    eng = SimulationEngine(cfg, seed=11)
    eng.world.walls = [w for w in eng.world.walls if not w.is_inner]
    p1 = eng.world.tanks["p1"]
    p2 = eng.world.tanks["p2"]
    p1.x, p1.y, p1.angle = 100.0, 200.0, 0.0
    p2.x, p2.y, p2.hp = 350.0, 200.0, 2
    eng.world.powerups.append(PowerUpPickup(id="pu_instant", item_type="laser", slot="weapon", x=p1.x, y=p1.y))
    eng.step({"p1": Action(), "p2": Action()})
    res = eng.step({"p1": Action(use_item=True), "p2": Action()})
    assert any(ev["type"] == "laser_fired" for ev in res.events)
    assert p2.hp == 1


def test_tank_inertia_acceleration_deceleration_and_wall_stop() -> None:
    cfg = _two_player_config(
        physics=PhysicsConfig(
            forward_speed=150.0,
            backward_speed=100.0,
            acceleration=900.0,
            deceleration=1100.0,
        ),
        powerups=PowerUpConfig(enabled=False),
    )
    eng = SimulationEngine(cfg, seed=12)
    eng.world.walls = [w for w in eng.world.walls if not w.is_inner]
    p1 = eng.world.tanks["p1"]
    p1.x, p1.y, p1.angle, p1.speed = 300.0, 300.0, 0.0, 0.0
    eng.world.tanks["p2"].x, eng.world.tanks["p2"].y = 700.0, 500.0

    # 1st tick accelerating forward: speed = 900 * (1/60) = 15.0 px/s (not instant 150)
    eng.step({"p1": Action(move=1), "p2": Action()})
    assert abs(p1.speed - 15.0) < 0.05

    # After 10 ticks total (0.167s), reaches full forward speed 150.0
    for _ in range(9):
        eng.step({"p1": Action(move=1), "p2": Action()})
    assert abs(p1.speed - 150.0) < 0.1

    # Releasing movement decelerates smoothly via deceleration=1100 instead of instant stop
    eng.step({"p1": Action(move=0), "p2": Action()})
    assert 125.0 < p1.speed < 140.0

    # After 10 ticks coasting, stops cleanly at 0.0
    for _ in range(10):
        eng.step({"p1": Action(move=0), "p2": Action()})
    assert p1.speed == 0.0

    # Head-on collision against left outer wall drops speed to 0
    p1.x, p1.y, p1.angle, p1.speed = 14.5, 300.0, math.pi, 100.0
    eng.step({"p1": Action(move=1), "p2": Action()})
    assert abs(p1.speed) < 35.0
    eng.step({"p1": Action(move=1), "p2": Action()})
    assert abs(p1.speed) < 1e-3


def test_hazard_purges_ground_powerups_and_spawns_only_in_safe_zone() -> None:
    cfg = _two_player_config(
        maze=MazeConfig(map_size="small"),
        powerups=PowerUpConfig(enabled=True, first_spawn_delay=0.05, spawn_interval=0.05, max_on_map=2),
        mode=ModeConfig(
            mode_id="free_for_all",
            ffa_round_duration_sec=20.0,
            ffa_flood_window_sec=20.0,
            ffa_flood_warning_sec=1.0,
            ffa_final_showdown_window_sec=5.0,
            ffa_flood_wave_safe_ratios=[0.50, 0.25],
        ),
    )
    eng = SimulationEngine(cfg, seed=21)
    # Advance until hazard cells appear
    for _ in range(90):
        cx, cy = eng.maze.cell_center(*eng.world.safe_center)
        eng.world.tanks["p1"].x, eng.world.tanks["p1"].y = cx - 15.0, cy
        eng.world.tanks["p2"].x, eng.world.tanks["p2"].y = cx + 15.0, cy
        eng.step({"p1": Action(), "p2": Action()})
        if eng.world.hazard_cells:
            break

    assert eng.world.hazard_cells
    hz_cell = eng.world.hazard_cells[0]
    hx, hy = eng.maze.cell_center(*hz_cell)
    eng.world.powerups.append(PowerUpPickup(id="pu_haz", item_type="shield", slot="buff", x=hx, y=hy))

    res = eng.step({"p1": Action(), "p2": Action()})
    assert not any(p.id == "pu_haz" for p in eng.world.powerups)
    assert any(ev["type"] == "powerup_destroyed_by_hazard" and ev["pickup_id"] == "pu_haz" for ev in res.events)

    # Run several spawn cycles and confirm every spawned powerup is outside hazard_cells
    hazard_set = set(eng.world.hazard_cells)
    for _ in range(15):
        eng.step({"p1": Action(), "p2": Action()})
        hazard_set = set(eng.world.hazard_cells)
        for p in eng.world.powerups:
            assert eng.maze.world_to_cell(p.x, p.y) not in hazard_set


def test_final_showdown_boundary_walls_and_overdrive() -> None:
    cfg = _two_player_config(
        maze=MazeConfig(map_size="small"),
        physics=PhysicsConfig(bullet_speed=340.0, ammo_refill_interval=0.9, max_ammo=7),
        mode=ModeConfig(
            mode_id="free_for_all",
            ffa_num_rounds=1,
            ffa_round_duration_sec=20.0,
            ffa_flood_window_sec=18.0,
            ffa_flood_warning_sec=2.0,
            ffa_final_showdown_window_sec=10.0,
            ffa_final_showdown_blink_sec=1.0,
            ffa_flood_wave_safe_ratios=[0.60, 0.30],
            ffa_final_showdown_bullet_speed_mult=1.3,
            ffa_final_showdown_refill_mult=0.5,
        ),
        powerups=PowerUpConfig(enabled=False),
    )
    eng = SimulationEngine(cfg, seed=77)
    p1 = eng.world.tanks["p1"]
    p2 = eng.world.tanks["p2"]

    for _ in range(11 * 60):
        cx, cy = eng.maze.cell_center(*eng.world.safe_center)
        p1.x, p1.y = cx - 16.0, cy
        p2.x, p2.y = cx + 16.0, cy
        res = eng.step({"p1": Action(), "p2": Action()})
        if eng.world.final_showdown:
            break

    assert eng.world.final_showdown
    assert eng.world.walls_dissolved
    # Solid boundary walls around the safe zone must be generated and present in world.walls & snapshot
    assert len(eng.world.showdown_walls) > 0
    assert all(w.wall_type == "solid" and not w.is_inner for w in eng.world.showdown_walls)
    assert len(res.state_snapshot["showdown_walls"]) == len(eng.world.showdown_walls)
    assert all(w in eng.world.walls for w in eng.world.showdown_walls)

    # Overdrive bullet speed = 340 * 1.3 = 442 px/s
    p1.angle = math.pi  # fire away from p2
    p1.ammo = 7
    p1.fire_cooldown = 0.0
    eng.world.bullets.clear()
    eng.step({"p1": Action(fire=True), "p2": Action()})
    assert len(eng.world.bullets) == 1
    b = eng.world.bullets[0]
    assert abs(math.hypot(b.vx, b.vy) - 340.0 * 1.3) < 1e-2

    # Overdrive ammo refill interval = 0.9 * 0.5 = 0.45s (27 ticks)
    assert p1.ammo == 6
    p1.ammo_refill_timer = 0.0
    for _ in range(27):
        eng.step({"p1": Action(), "p2": Action()})
    assert p1.ammo == 7


def test_initial_spawns_maximize_separation() -> None:
    from tank_arena.core.maze import bfs_distances

    parts = [ParticipantConfig(id=f"p{i}", name=f"P{i}", role="bot") for i in range(4)]
    cfg = MatchConfig(maze=MazeConfig(map_size="medium"), participants=parts)
    eng = SimulationEngine(cfg, seed=42)
    cells = [eng.maze.world_to_cell(t.x, t.y) for t in eng.world.tanks.values()]
    assert len(set(cells)) == 4
    min_graph = min(
        bfs_distances(eng.maze.adj, cells[i])[cells[j]]
        for i in range(4)
        for j in range(i + 1, 4)
    )
    assert min_graph >= 6


def test_deathmatch_respawn_invuln_and_ranking() -> None:
    cfg = _two_player_config(
        mode=ModeConfig(mode_id="deathmatch", dm_duration_sec=10.0, dm_respawn_delay=0.5, dm_respawn_invuln=1.5),
        powerups=PowerUpConfig(enabled=False),
    )
    eng = SimulationEngine(cfg, seed=2)
    p2 = eng.world.tanks["p2"]
    eng.apply_damage(p2, attacker_id="p1", amount=1, source="bullet", cause="direct_hit")
    assert not p2.alive
    assert p2.deaths == 1

    # Advance 0.55s -> respawns with invuln
    for _ in range(34):
        eng.step({"p1": Action(), "p2": Action()})
    assert p2.alive
    assert p2.invuln_timer > 0.0

    # Firing cancels invuln immediately
    eng.step({"p1": Action(), "p2": Action(fire=True)})
    assert p2.invuln_timer == 0.0

    standings = eng.mode.compute_standings(eng.world, eng.config)
    assert standings[0]["id"] == "p1"
    assert standings[0]["net_kills"] == 1


def test_ffa_bfs_flood_connectivity_and_forced_final_showdown() -> None:
    cfg = _two_player_config(
        maze=MazeConfig(map_size="small"),
        mode=ModeConfig(
            mode_id="free_for_all",
            ffa_num_rounds=2,
            ffa_round_duration_sec=50.0,
            ffa_flood_window_sec=40.0,
            ffa_flood_warning_sec=4.0,
            ffa_final_showdown_window_sec=10.0,
            ffa_final_showdown_blink_sec=2.0,
        ),
        powerups=PowerUpConfig(enabled=False),
    )
    eng = SimulationEngine(cfg, seed=99)

    saw_hazard = False
    first_warning_time_left: float | None = None
    first_hazard_time_left: float | None = None
    blink_trigger_time_left: float | None = None
    fs_trigger_time_left: float | None = None
    for _ in range(50 * 60 + 10):
        # Keep both tanks at current safe_center so they survive into FINAL SHOWDOWN
        cx, cy = eng.maze.cell_center(*eng.world.safe_center)
        eng.world.tanks["p1"].x, eng.world.tanks["p1"].y = cx - 15.0, cy
        eng.world.tanks["p2"].x, eng.world.tanks["p2"].y = cx + 15.0, cy
        res = eng.step({"p1": Action(), "p2": Action()})
        if first_warning_time_left is None and res.state_snapshot["warning_cells"]:
            first_warning_time_left = res.time_left
        if res.state_snapshot["hazard_cells"]:
            if first_hazard_time_left is None:
                first_hazard_time_left = res.time_left
            saw_hazard = True
            # Verify all non-hazard cells form a SINGLE connected component in maze.adj!
            hazards = {tuple(c) for c in res.state_snapshot["hazard_cells"]}
            safe_cells = [
                (c, r)
                for r in range(eng.maze.rows)
                for c in range(eng.maze.cols)
                if (c, r) not in hazards
            ]
            assert eng.world.safe_center in safe_cells
            visited = {eng.world.safe_center}
            q = deque([eng.world.safe_center])
            safe_set = set(safe_cells)
            while q:
                cur = q.popleft()
                for nb in eng.maze.adj[cur]:
                    if nb in safe_set and nb not in visited:
                        visited.add(nb)
                        q.append(nb)
            assert visited == safe_set
        if blink_trigger_time_left is None and eng.world.wall_blink:
            blink_trigger_time_left = res.time_left
            assert not eng.world.final_showdown
            assert not eng.world.walls_dissolved
            assert any(w.is_inner for w in eng.world.walls)
        if eng.world.final_showdown:
            fs_trigger_time_left = res.time_left
            break

    assert saw_hazard
    assert first_warning_time_left is not None and 39.5 <= first_warning_time_left <= 40.0
    assert first_hazard_time_left is not None and 35.5 <= first_hazard_time_left <= 36.1
    # Wall blink warning starts at time_left == 12s (2s before FINAL SHOWDOWN)
    assert blink_trigger_time_left is not None and 11.9 <= blink_trigger_time_left <= 12.05
    # FINAL SHOWDOWN starts and dissolves all inner walls strictly at time_left == 10s
    assert fs_trigger_time_left is not None and 9.9 <= fs_trigger_time_left <= 10.05
    assert eng.world.final_showdown
    assert eng.world.walls_dissolved
    assert not eng.world.wall_blink
    assert all(not w.is_inner for w in eng.world.walls)
    assert not eng.world.round_over

    # Advance remaining ~10s -> round ends strictly at time_left == 0 with NO extra overtime!
    for _ in range(int(10.5 * 60)):
        cx, cy = eng.maze.cell_center(*eng.world.safe_center)
        eng.world.tanks["p1"].x, eng.world.tanks["p1"].y = cx - 15.0, cy
        eng.world.tanks["p2"].x, eng.world.tanks["p2"].y = cx + 15.0, cy
        res = eng.step({"p1": Action(), "p2": Action()})
        if res.round_over:
            break
    assert eng.world.round_over
    assert eng.world.round_winner_id is None
    assert eng.world.time_left == 0.0
    assert abs(eng.world.elapsed - 50.0) <= 0.1


def test_ffa_scoring_no_placement_no_suicide_penalty() -> None:
    cfg = MatchConfig(
        mode=ModeConfig(mode_id="free_for_all", ffa_num_rounds=1),
        powerups=PowerUpConfig(enabled=False),
        participants=[
            ParticipantConfig(id="p1", name="P1", role="bot", color="#dc2626"),
            ParticipantConfig(id="p2", name="P2", role="bot", color="#2563eb"),
            ParticipantConfig(id="p3", name="P3", role="bot", color="#16a34a"),
        ],
    )
    eng = SimulationEngine(cfg, seed=5)
    p1, p2, p3 = eng.world.tanks["p1"], eng.world.tanks["p2"], eng.world.tanks["p3"]

    # p3 commits suicide -> tracked in suicides stat, but score stays 0 (no deduction)
    eng.apply_damage(p3, attacker_id="p3", amount=1, source="bullet", cause="self_ricochet")
    assert not p3.alive
    assert p3.suicides == 1
    assert p3.score == 0.0

    # p1 kills p2 -> round ends; p1 gets 2 (win) + 1 (kill) = 3.0; p2 (2nd place) gets 0.0 (no placement bonus)
    eng.apply_damage(p2, attacker_id="p1", amount=1, source="bullet", cause="direct_hit")
    res = eng.step({"p1": Action(), "p2": Action(), "p3": Action()})
    assert res.round_over
    assert res.round_winner_id == "p1"
    assert p1.wins == 1 and p1.kills == 1 and p1.score == 3.0
    assert p2.score == 0.0
    assert p3.score == 0.0


def test_ffa_wave_safe_ratios_schedule_and_empty_default() -> None:
    # Invalid wave ratios must be rejected
    for bad in ([0.0], [1.2], [-0.1]):
        with pytest.raises(ValidationError):
            ModeConfig(ffa_flood_wave_safe_ratios=bad)

    # Empty list falls back to [0.70, 0.40, 0.20, 0.10]
    assert ModeConfig(ffa_flood_wave_safe_ratios=[]).ffa_flood_wave_safe_ratios == [
        0.70,
        0.40,
        0.20,
        0.10,
    ]

    # Ratios are normalized to descending order
    norm = ModeConfig(ffa_flood_wave_safe_ratios=[0.30, 0.70, 0.50])
    assert norm.ffa_flood_wave_safe_ratios == [0.70, 0.50, 0.30]

    # On a large maze (16x11 = 176 cells), [0.70, 0.50, 0.30] produces 3 exact waves before FINAL SHOWDOWN
    cfg = _two_player_config(
        maze=MazeConfig(map_size="large"),
        mode=ModeConfig(
            mode_id="free_for_all",
            ffa_num_rounds=1,
            ffa_round_duration_sec=50.0,
            ffa_flood_window_sec=40.0,
            ffa_flood_warning_sec=4.0,
            ffa_final_showdown_window_sec=10.0,
            ffa_flood_wave_safe_ratios=[0.70, 0.50, 0.30],
        ),
        powerups=PowerUpConfig(enabled=False),
    )

    def _run_flood_trace(seed: int) -> tuple[list[int], list[set[tuple[int, int]]], list[tuple[int, int]]]:
        eng = SimulationEngine(cfg, seed=seed)
        wave_counts: list[int] = []
        wave_hazards: list[set[tuple[int, int]]] = []
        centers: list[tuple[int, int]] = []
        prev_hazards: set[tuple[int, int]] = set()
        for _ in range(50 * 60):
            cx, cy = eng.maze.cell_center(*eng.world.safe_center)
            eng.world.tanks["p1"].x, eng.world.tanks["p1"].y = cx - 15.0, cy
            eng.world.tanks["p2"].x, eng.world.tanks["p2"].y = cx + 15.0, cy
            res = eng.step({"p1": Action(), "p2": Action()})
            cur_hazards = {tuple(c) for c in res.state_snapshot["hazard_cells"]}
            if cur_hazards != prev_hazards:
                assert prev_hazards.issubset(cur_hazards)
                wave_counts.append(len(cur_hazards))
                wave_hazards.append(cur_hazards)
                centers.append(eng.world.safe_center)
                prev_hazards = cur_hazards
            if eng.world.final_showdown:
                break
        return wave_counts, wave_hazards, centers

    total_cells = 16 * 11
    wave_counts, wave_hazards, centers_42 = _run_flood_trace(42)
    assert wave_counts == [
        total_cells - round(total_cells * 0.70),
        total_cells - round(total_cells * 0.50),
        total_cells - round(total_cells * 0.30),
    ]

    # Deterministic for the same seed
    wave_counts_dup, wave_hazards_dup, centers_dup = _run_flood_trace(42)
    assert wave_counts_dup == wave_counts
    assert wave_hazards_dup == wave_hazards
    assert centers_dup == centers_42

    # Different seeds produce different random safe regions / centers
    _, wave_hazards_7, centers_7 = _run_flood_trace(7)
    _, wave_hazards_99, centers_99 = _run_flood_trace(99)
    assert len({tuple(centers_42), tuple(centers_7), tuple(centers_99)}) >= 2
    assert len({frozenset(wave_hazards[-1]), frozenset(wave_hazards_7[-1]), frozenset(wave_hazards_99[-1])}) >= 2

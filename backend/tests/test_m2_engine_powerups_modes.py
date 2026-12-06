from __future__ import annotations

import ast
from collections import deque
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
    RapidFireConfig,
    ShieldConfig,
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


def test_powerups_rapid_fire_shield_laser_and_slots() -> None:
    cfg = _two_player_config(
        physics=PhysicsConfig(tank_max_hp=2, max_ammo=5, self_damage_enabled=False),
        powerups=PowerUpConfig(
            enabled=True,
            rapid_fire=RapidFireConfig(enabled=True, duration=7.0, burst_count=5, burst_interval=0.06),
            shield=ShieldConfig(enabled=True, duration=7.0, max_hits=3),
            laser=LaserConfig(enabled=True, duration=7.0, charges=1, max_length_cells=12.0, max_bounces=5),
        ),
    )
    eng = SimulationEngine(cfg, seed=10)
    p1 = eng.world.tanks["p1"]
    p2 = eng.world.tanks["p2"]

    # Pickup rapid_fire (weapon) + shield (buff) -> must coexist!
    eng.world.powerups.append(PowerUpPickup(id="pu1", item_type="rapid_fire", slot="weapon", x=p1.x, y=p1.y))
    eng.world.powerups.append(PowerUpPickup(id="pu2", item_type="shield", slot="buff", x=p1.x, y=p1.y))
    eng.step({"p1": Action(), "p2": Action()})
    assert p1.active_weapon is not None and p1.active_weapon.id == "rapid_fire"
    assert any(b.id == "shield" and b.stacks == 3 for b in p1.buffs)

    # Fire rapid_fire: 1 ammo consumed -> 5 bullets over 0.24s
    ammo_before = p1.ammo
    eng.step({"p1": Action(fire=True), "p2": Action()})
    assert p1.ammo == ammo_before - 1
    fired_total = sum(1 for e in eng.world.events if e.type == "bullet_fired" and e.data.get("owner_id") == "p1")
    for _ in range(20):
        eng.step({"p1": Action(), "p2": Action()})
    fired_total = sum(1 for e in eng.world.events if e.type == "bullet_fired" and e.data.get("owner_id") == "p1")
    assert fired_total == 5

    # Shield absorbs 3 bullet hits, does NOT block poison
    eng.apply_damage(p1, attacker_id="p2", amount=1, source="bullet", cause="direct_hit")
    eng.apply_damage(p1, attacker_id="p2", amount=1, source="laser", cause="laser")
    assert p1.hp == 2
    assert p1.buffs[0].stacks == 1
    # Poison bypasses shield!
    eng.apply_damage(p1, attacker_id=None, amount=1, source="poison", cause="poison")
    assert p1.hp == 1
    assert p1.buffs[0].stacks == 1
    # 3rd bullet hit breaks shield
    eng.apply_damage(p1, attacker_id="p2", amount=1, source="bullet", cause="direct_hit")
    assert p1.hp == 1
    assert not any(b.id == "shield" for b in p1.buffs)

    # Laser overwrites rapid_fire (weapon slot) and expires after 7s if unfired
    eng.world.powerups.append(PowerUpPickup(id="pu3", item_type="laser", slot="weapon", x=p1.x, y=p1.y))
    eng.step({"p1": Action(), "p2": Action()})
    assert p1.active_weapon is not None and p1.active_weapon.id == "laser"
    for _ in range(7 * 60 + 2):
        eng.step({"p1": Action(), "p2": Action()})
    assert p1.active_weapon is None

    # Laser firing charges for 0.3s (locking movement/turn + exposing guide line), then fires
    eng.world.walls = [w for w in eng.world.walls if not w.is_inner]
    p1.x, p1.y, p1.angle = 100.0, 200.0, 0.0
    p2.x, p2.y, p2.hp = 350.0, 200.0, 2
    eng.world.powerups.append(PowerUpPickup(id="pu4", item_type="laser", slot="weapon", x=p1.x, y=p1.y))
    eng.step({"p1": Action(), "p2": Action()})
    res = eng.step({"p1": Action(move=1, turn=1, fire=True), "p2": Action()})
    assert any(ev["type"] == "laser_charging" for ev in res.events)
    assert not any(ev["type"] == "laser_fired" for ev in res.events)
    assert p1.x == 100.0 and p1.y == 200.0 and p1.angle == 0.0
    assert p2.hp == 2
    p1_snap = next(t for t in res.state_snapshot["tanks"] if t["id"] == "p1")
    assert p1_snap["active_weapon"]["charge_timer"] == 0.3
    assert len(p1_snap["active_weapon"]["aim_points"]) >= 2

    # During charge, p1 cannot move or turn; fires on the 18th tick (0.3s elapsed)
    fired_res = None
    for _ in range(17):
        step_res = eng.step({"p1": Action(move=1, turn=1), "p2": Action()})
        assert p1.x == 100.0 and p1.y == 200.0 and p1.angle == 0.0
        assert not any(ev["type"] == "laser_fired" for ev in step_res.events)
    fired_res = eng.step({"p1": Action(move=1, turn=1), "p2": Action()})
    assert any(ev["type"] == "laser_fired" for ev in fired_res.events)
    assert p2.hp == 1
    assert p1.active_weapon is None

    # If killed during laser charge, the laser does NOT fire
    p1.fire_cooldown = 0.0
    eng.world.powerups.append(PowerUpPickup(id="pu5", item_type="laser", slot="weapon", x=p1.x, y=p1.y))
    eng.step({"p1": Action(), "p2": Action()})
    res_c = eng.step({"p1": Action(fire=True), "p2": Action()})
    assert any(ev["type"] == "laser_charging" for ev in res_c.events)
    for _ in range(5):
        eng.step({"p1": Action(), "p2": Action()})
    eng.apply_damage(p1, attacker_id="p2", amount=p1.hp, source="bullet", cause="direct_hit")
    assert not p1.alive
    assert p1.active_weapon is None
    for _ in range(25):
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
    res = eng.step({"p1": Action(fire=True), "p2": Action()})
    assert any(ev["type"] == "laser_fired" for ev in res.events)
    assert p2.hp == 1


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

    # Empty list falls back to [0.70, 0.50, 0.30]
    assert ModeConfig(ffa_flood_wave_safe_ratios=[]).ffa_flood_wave_safe_ratios == [
        0.70,
        0.50,
        0.30,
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

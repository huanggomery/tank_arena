from __future__ import annotations

import ast
import json
import math
from pathlib import Path
import shutil
import tomllib
from uuid import uuid4

from pydantic import ValidationError
import pytest

from helpers.assertions import assert_clean_contestants_dir, assert_valid_observation
from helpers.bots import make_dummy_observation
from helpers.cli import run_arena_cli, run_git


def _ast_imports_and_calls(py_file: Path) -> tuple[set[str], set[str]]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    imports: set[str] = set()
    calls: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name)
                imports.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imports.add(node.module)
                imports.add(node.module.split(".")[0])
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                calls.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                calls.add(node.func.attr)
                if isinstance(node.func.value, ast.Name):
                    calls.add(f"{node.func.value.id}.{node.func.attr}")
    return imports, calls


# =============================================================================
# Feature #1: Git & Workspace Hygiene
# =============================================================================


@pytest.mark.tier1
@pytest.mark.feature("F1")
def test_git_repository_initialized_and_status_succeeds(repo_root: Path) -> None:
    assert (repo_root / ".git").is_dir()
    rev = run_git("rev-parse", "--is-inside-work-tree", cwd=repo_root)
    assert rev.returncode == 0, rev.combined_output
    assert rev.stdout.strip() == "true"

    status = run_git("status", "--short", cwd=repo_root)
    assert status.returncode == 0, status.combined_output


@pytest.mark.tier1
@pytest.mark.feature("F1")
def test_gitignore_ignores_python_artifacts(repo_root: Path) -> None:
    python_artifacts = [
        "__pycache__/foo.pyc",
        "module.pyc",
        ".venv/bin/python",
        ".pytest_cache/README.md",
        "tank_arena.egg-info/PKG-INFO",
        "build/lib/mod.py",
        "dist/tank_arena-0.1.0.whl",
    ]
    for rel in python_artifacts:
        res = run_git("check-ignore", "-q", rel, cwd=repo_root)
        assert res.returncode == 0, f"Expected Python artifact '{rel}' to be gitignored"


@pytest.mark.tier1
@pytest.mark.feature("F1")
def test_gitignore_ignores_node_and_vite_artifacts(repo_root: Path) -> None:
    node_artifacts = [
        "node_modules/vite/index.js",
        "frontend/node_modules/pkg/index.js",
        "frontend/dist/index.html",
        "frontend/dist-ssr/entry.js",
        "frontend/.vite/deps/chunk.js",
    ]
    for rel in node_artifacts:
        res = run_git("check-ignore", "-q", rel, cwd=repo_root)
        assert res.returncode == 0, f"Expected Node/Vite artifact '{rel}' to be gitignored"


@pytest.mark.tier1
@pytest.mark.feature("F1")
def test_gitignore_ignores_runtime_artifacts(repo_root: Path) -> None:
    runtime_artifacts = [
        "replays/sample_match.json",
        "logs/server.log",
        "debug.log",
        ".env",
        ".DS_Store",
    ]
    for rel in runtime_artifacts:
        res = run_git("check-ignore", "-q", rel, cwd=repo_root)
        assert res.returncode == 0, f"Expected runtime artifact '{rel}' to be gitignored"


@pytest.mark.tier1
@pytest.mark.feature("F1")
def test_contestants_dir_contains_no_sample_contestants(contestants_dir: Path) -> None:
    assert (contestants_dir / ".gitkeep").is_file()
    assert_clean_contestants_dir(contestants_dir)


@pytest.mark.tier1
@pytest.mark.feature("F1")
def test_replays_dir_is_clean_with_gitkeep(replays_dir: Path) -> None:
    assert replays_dir.is_dir()
    assert (replays_dir / ".gitkeep").is_file()
    json_files = list(replays_dir.glob("*.json"))
    assert json_files == [], f"Unexpected JSON files in replays/: {json_files}"


@pytest.mark.tier2
@pytest.mark.feature("F1")
def test_gitignore_negation_and_boundary_patterns(repo_root: Path) -> None:
    # .env.example must NOT be ignored due to !.env.example negation
    negated = run_git("check-ignore", "-q", ".env.example", cwd=repo_root)
    assert negated.returncode == 1, ".env.example should NOT be ignored by .gitignore"

    # .gitkeep files must NOT be ignored
    for keep_file in ("contestants/.gitkeep", "replays/.gitkeep"):
        res = run_git("check-ignore", "-q", keep_file, cwd=repo_root)
        assert res.returncode == 1, f"{keep_file} should NOT be ignored"

    # .env.* variants MUST be ignored
    env_local = run_git("check-ignore", "-q", ".env.local", cwd=repo_root)
    assert env_local.returncode == 0


@pytest.mark.tier2
@pytest.mark.feature("F1")
def test_gitignore_nested_artifact_paths(repo_root: Path) -> None:
    nested = [
        "backend/tank_arena/__pycache__/engine.cpython-311.pyc",
        "backend/tank_arena_sdk/__pycache__/models.cpython-311.pyo",
        "frontend/src/.vite/cache.json",
        "frontend/env.local",
        "nested/dir/.DS_Store",
    ]
    for rel in nested:
        res = run_git("check-ignore", "-q", rel, cwd=repo_root)
        assert res.returncode == 0, f"Expected nested path '{rel}' to be gitignored"


@pytest.mark.tier2
@pytest.mark.feature("F1")
def test_contestants_dir_has_no_hidden_or_non_gitkeep_entries(contestants_dir: Path) -> None:
    entries = sorted(p.name for p in contestants_dir.iterdir())
    assert entries == [".gitkeep"], f"Expected only ['.gitkeep'] in contestants/, got {entries}"


@pytest.mark.tier2
@pytest.mark.feature("F1")
def test_pyproject_packaging_and_arena_cli_entrypoint(repo_root: Path) -> None:
    pyproject = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["name"] == "tank-arena"
    assert pyproject["project"]["scripts"]["arena-cli"] == "tank_arena.cli.main:main"
    find_cfg = pyproject["tool"]["setuptools"]["packages"]["find"]
    assert find_cfg["where"] == ["backend"]
    assert "tank_arena*" in find_cfg["include"]
    assert "tank_arena_sdk*" in find_cfg["include"]

    cli_res = run_arena_cli("--help", cwd=repo_root)
    assert cli_res.returncode == 0, cli_res.combined_output


@pytest.mark.tier2
@pytest.mark.feature("F1")
def test_temp_contestant_factory_cleans_nested_dirs_and_pycache(
    contestants_dir: Path,
) -> None:
    from conftest import TempContestantFactory

    bot_name = f"e2e_tmp_{uuid4().hex[:8]}"
    factory = TempContestantFactory(contestants_dir=contestants_dir)
    created_dir: Path | None = None
    try:
        name, created_dir = factory.create(
            name=bot_name,
            files={
                "bot.py": "from tank_arena_sdk import Action, BaseBot\n",
                "__pycache__/bot.cpython-311.pyc": "dummy",
                "sub/helper.py": "VALUE = 1\n",
            },
        )
        assert name == bot_name
        assert (created_dir / "__pycache__" / "bot.cpython-311.pyc").is_file()
        assert (created_dir / "sub" / "helper.py").is_file()
    finally:
        for p in reversed(factory.tracked):
            if p.exists():
                shutil.rmtree(p)

    assert created_dir is not None and not created_dir.exists()
    assert (contestants_dir / ".gitkeep").is_file()
    assert_clean_contestants_dir(contestants_dir)


@pytest.mark.tier2
@pytest.mark.feature("F1")
def test_replay_tracker_cleans_temp_replays_preserving_gitkeep(
    replays_dir: Path,
) -> None:
    from conftest import ReplayTracker

    baseline = set(replays_dir.glob("*.json"))
    tracker = ReplayTracker(replays_dir=replays_dir, baseline_files=baseline)
    temp_replay = replays_dir / f"e2e_tmp_{uuid4().hex[:8]}.json"
    try:
        temp_replay.write_text(json.dumps({"match_id": "tmp"}), encoding="utf-8")
        new_files = tracker.new_files()
        assert temp_replay in new_files
    finally:
        for path in tracker.new_files():
            path.unlink(missing_ok=True)

    assert not temp_replay.exists()
    assert (replays_dir / ".gitkeep").is_file()


# =============================================================================
# Feature #2: Bot SDK Contracts (tank_arena_sdk)
# =============================================================================


@pytest.mark.tier1
@pytest.mark.feature("F2")
def test_sdk_exports_and_alias_identity() -> None:
    import tank_arena.sdk as internal_sdk
    import tank_arena_sdk as public_sdk

    expected_exports = {
        "Action",
        "ActiveWeaponView",
        "BaseBot",
        "BuffView",
        "BulletView",
        "HeldItemView",
        "MapInfoView",
        "MatchView",
        "Observation",
        "PowerUpView",
        "SelfTankView",
        "TankView",
        "WallView",
    }
    assert set(public_sdk.__all__) == expected_exports
    for symbol in expected_exports:
        assert getattr(public_sdk, symbol) is getattr(internal_sdk, symbol)


@pytest.mark.tier1
@pytest.mark.feature("F2")
def test_action_defaults_and_valid_values() -> None:
    from tank_arena_sdk import Action

    default_action = Action()
    assert default_action.move == 0
    assert default_action.turn == 0
    assert default_action.fire is False
    assert default_action.interact is False
    assert default_action.skill == 0

    for move in (-1, 0, 1):
        for turn in (-1, 0, 1):
            act = Action(move=move, turn=turn, fire=True)
            assert act.move == move
            assert act.turn == turn
            assert act.fire is True


@pytest.mark.tier1
@pytest.mark.feature("F2")
def test_all_sdk_view_models_and_observation_construction() -> None:
    from tank_arena_sdk import (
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

    weapon = ActiveWeaponView(id="laser", remaining_time=5.5, charges=1)
    buff = BuffView(id="shield", stacks=3, remaining_time=6.0)
    self_tank = SelfTankView(
        id="p1",
        x=50.0,
        y=50.0,
        angle=0.5,
        hp=2,
        max_hp=3,
        alive=True,
        invuln=False,
        active_weapon=weapon,
        buffs=[buff],
        ammo=4,
        max_ammo=5,
        fire_cooldown=0.1,
        invuln_timer=0.0,
    )
    other = TankView(
        id="b1",
        x=250.0,
        y=150.0,
        angle=1.5,
        hp=3,
        max_hp=3,
        alive=True,
        invuln=True,
    )
    bullet = BulletView(
        id="bul_1",
        x=80.0,
        y=50.0,
        vx=260.0,
        vy=0.0,
        bounces_left=5,
        age=0.2,
        owner_id="p1",
    )
    pickup = PowerUpView(id="pu_1", item_type="shield", slot="buff", x=350.0, y=250.0)
    wall = WallView(x1=0.0, y1=0.0, x2=700.0, y2=0.0)
    match = MatchView(
        mode_id="free_for_all",
        round_index=1,
        total_rounds=10,
        elapsed=12.5,
        time_left=77.5,
        scores={"p1": 5.0, "b1": 2.0},
        tick=750,
    )
    map_info = MapInfoView(cols=7, rows=5, cell_size=100.0)
    obs = Observation(
        self_tank=self_tank,
        tanks=[self_tank, other],
        bullets=[bullet],
        powerups=[pickup],
        walls=[wall],
        hazard_cells=[(0, 0)],
        warning_cells=[(1, 0)],
        safe_center=(3, 2),
        final_showdown=False,
        match=match,
        map_info=map_info,
    )
    assert_valid_observation(obs)
    assert obs.self_tank.active_weapon is not None
    assert obs.self_tank.active_weapon.charges == 1
    assert obs.self_tank.buffs[0].stacks == 3
    assert obs.walls[0].wall_type == "solid"


@pytest.mark.tier1
@pytest.mark.feature("F2")
def test_base_bot_subclass_lifecycle_and_act() -> None:
    from tank_arena_sdk import Action, BaseBot, Observation

    class DummyBot(BaseBot):
        name = "DummyE2EBot"

        def __init__(self) -> None:
            self.started_with: tuple[dict, dict] | None = None

        def on_round_start(self, map_info: dict, config: dict) -> None:
            self.started_with = (map_info, config)

        def act(self, obs: Observation) -> Action:
            return Action(move=1, turn=-1, fire=obs.self_tank.ammo > 0)

    bot = DummyBot()
    assert bot.name == "DummyE2EBot"
    bot.on_round_start({"cols": 7, "rows": 5}, {"mode": "free_for_all"})
    assert bot.started_with == ({"cols": 7, "rows": 5}, {"mode": "free_for_all"})

    obs = make_dummy_observation()
    action = bot.act(obs)
    assert action == Action(move=1, turn=-1, fire=True)


@pytest.mark.tier1
@pytest.mark.feature("F2")
def test_observation_json_serialization_roundtrip() -> None:
    from tank_arena_sdk import Observation

    obs = make_dummy_observation(cols=10, rows=7, tick=42)
    payload = obs.model_dump_json()
    restored = Observation.model_validate_json(payload)
    assert restored == obs
    assert restored.match.tick == 42
    assert restored.map_info.cols == 10


@pytest.mark.tier1
@pytest.mark.feature("F2")
def test_sdk_layer1_isolation_no_core_or_runtime_deps(backend_dir: Path) -> None:
    sdk_files = list((backend_dir / "tank_arena_sdk").glob("*.py")) + list(
        (backend_dir / "tank_arena" / "sdk").glob("*.py")
    )
    assert len(sdk_files) >= 3
    forbidden = {
        "tank_arena.core",
        "tank_arena.bots",
        "tank_arena.runtime",
        "tank_arena.server",
        "numpy",
        "fastapi",
        "uvicorn",
        "starlette",
        "websockets",
        "asyncio",
        "time",
    }
    for py_file in sdk_files:
        imports, _ = _ast_imports_and_calls(py_file)
        violating = {
            imp for imp in imports if imp in forbidden or imp.startswith("tank_arena.core")
        }
        assert not violating, f"Forbidden Layer 1 imports in {py_file}: {sorted(violating)}"


@pytest.mark.tier2
@pytest.mark.feature("F2")
def test_base_bot_cannot_instantiate_directly_or_without_act() -> None:
    from tank_arena_sdk import BaseBot

    with pytest.raises(TypeError):
        BaseBot()  # type: ignore[abstract]

    class IncompleteBot(BaseBot):
        name = "Incomplete"

    with pytest.raises(TypeError):
        IncompleteBot()  # type: ignore[abstract]


@pytest.mark.tier2
@pytest.mark.feature("F2")
def test_action_rejects_out_of_range_and_wrong_type_inputs() -> None:
    from tank_arena_sdk import Action

    for bad_move in (-2, 2, "1", 0.5):
        with pytest.raises(ValidationError):
            Action(move=bad_move)  # type: ignore[arg-type]

    for bad_turn in (-2, 2, "-1", 1.5):
        with pytest.raises(ValidationError):
            Action(turn=bad_turn)  # type: ignore[arg-type]


@pytest.mark.tier2
@pytest.mark.feature("F2")
def test_sdk_models_are_frozen_immutable() -> None:
    from tank_arena_sdk import (
        Action,
        ActiveWeaponView,
        BuffView,
        BulletView,
        MapInfoView,
        MatchView,
        PowerUpView,
        WallView,
    )

    obs = make_dummy_observation()
    instances = [
        Action(),
        ActiveWeaponView(id="rapid_fire", remaining_time=3.0),
        BuffView(id="shield", stacks=2, remaining_time=4.0),
        obs.self_tank,
        obs.tanks[1],
        BulletView(id="b", x=1.0, y=2.0, vx=3.0, vy=4.0, bounces_left=1, age=0.0, owner_id="p1"),
        PowerUpView(id="p", item_type="laser", slot="weapon", x=50.0, y=50.0),
        WallView(x1=0.0, y1=0.0, x2=100.0, y2=0.0),
        MatchView(
            mode_id="deathmatch",
            round_index=1,
            total_rounds=1,
            elapsed=0.0,
            time_left=180.0,
            tick=0,
        ),
        MapInfoView(cols=7, rows=5, cell_size=100.0),
        obs,
    ]
    for model in instances:
        field_name = next(iter(type(model).model_fields))
        with pytest.raises(ValidationError):
            setattr(model, field_name, getattr(model, field_name))


@pytest.mark.tier2
@pytest.mark.feature("F2")
def test_powerup_slot_and_wall_type_literal_validation() -> None:
    from tank_arena_sdk import PowerUpView, WallView

    for valid_slot in ("weapon", "buff", "instant"):
        pv = PowerUpView(id="p", item_type="x", slot=valid_slot, x=0.0, y=0.0)
        assert pv.slot == valid_slot

    with pytest.raises(ValidationError):
        PowerUpView(id="p", item_type="x", slot="passive", x=0.0, y=0.0)  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        WallView(x1=0.0, y1=0.0, x2=10.0, y2=0.0, wall_type="glass")  # type: ignore[arg-type]


@pytest.mark.tier2
@pytest.mark.feature("F2")
def test_observation_rejects_missing_fields_and_invalid_tuples() -> None:
    from tank_arena_sdk import Observation

    obs = make_dummy_observation()
    raw = obs.model_dump()
    del raw["self_tank"]
    with pytest.raises(ValidationError):
        Observation.model_validate(raw)

    raw2 = obs.model_dump()
    raw2["safe_center"] = (1, 2, 3)
    with pytest.raises(ValidationError):
        Observation.model_validate(raw2)


@pytest.mark.tier2
@pytest.mark.feature("F2")
def test_self_tank_inheritance_and_mutable_default_isolation() -> None:
    from tank_arena_sdk import MatchView, SelfTankView, TankView

    assert issubclass(SelfTankView, TankView)
    t1 = TankView(id="a", x=0.0, y=0.0, angle=0.0, hp=1, max_hp=1, alive=True, invuln=False)
    t2 = TankView(id="b", x=0.0, y=0.0, angle=0.0, hp=1, max_hp=1, alive=True, invuln=False)
    assert t1.buffs is not t2.buffs

    m1 = MatchView(mode_id="free_for_all", round_index=1, total_rounds=10, elapsed=0.0, time_left=90.0, tick=0)
    m2 = MatchView(mode_id="free_for_all", round_index=1, total_rounds=10, elapsed=0.0, time_left=90.0, tick=0)
    assert m1.scores is not m2.scores


@pytest.mark.tier2
@pytest.mark.feature("F2")
def test_phase3_sdk_hooks_validate_without_breaking_phase1() -> None:
    from tank_arena_sdk import Action, TankView, WallView

    act = Action(move=0, turn=0, fire=False, interact=True, skill=2)
    assert act.interact is True
    assert act.skill == 2

    tank = TankView(
        id="t1",
        team_id="attackers",
        x=50.0,
        y=50.0,
        angle=0.0,
        hp=3,
        max_hp=3,
        alive=True,
        invuln=False,
    )
    assert tank.team_id == "attackers"

    wall = WallView(x1=0.0, y1=0.0, x2=100.0, y2=0.0, wall_type="destructible")
    assert wall.wall_type == "destructible"


# =============================================================================
# Feature #3: 60 Hz Core Config, Types & RL Boundary
# =============================================================================


@pytest.mark.tier1
@pytest.mark.feature("F3")
def test_physics_config_default_constants() -> None:
    from tank_arena.core.config import PhysicsConfig

    cfg = PhysicsConfig()
    assert math.isclose(cfg.dt, 1.0 / 60.0, rel_tol=0.0, abs_tol=1e-12)
    assert cfg.cell_size == 100.0
    assert cfg.tank_radius == 14.0
    assert cfg.bullet_radius == 4.0
    assert cfg.barrel_length == 20.0
    assert cfg.pickup_radius == 24.0
    assert cfg.forward_speed == 150.0
    assert cfg.backward_speed == 100.0
    assert cfg.acceleration == 900.0
    assert cfg.deceleration == 1100.0
    assert cfg.turn_speed == 3.4
    assert cfg.bullet_speed == 340.0
    assert cfg.max_ammo == 7
    assert cfg.fire_cooldown == 0.2
    assert cfg.ammo_refill_interval == 0.9
    assert cfg.bullet_lifetime == 6.0
    assert cfg.bullet_max_bounces == 6
    assert cfg.self_damage_enabled is True
    assert cfg.self_damage_grace == 0.15
    assert cfg.tank_max_hp == 1
    assert cfg.hit_flash_duration == 0.12


@pytest.mark.tier1
@pytest.mark.feature("F3")
def test_maze_config_presets_and_partial_override() -> None:
    from tank_arena.core.config import MazeConfig

    small = MazeConfig(map_size="small")
    medium = MazeConfig(map_size="medium")
    large = MazeConfig(map_size="large")

    assert (small.cols, small.rows) == (10, 7)
    assert (medium.cols, medium.rows) == (13, 9)
    assert (large.cols, large.rows) == (16, 11)
    assert small.loop_ratio == 0.28

    partial = MazeConfig(map_size="medium", cols=11)
    assert (partial.cols, partial.rows) == (11, 9)


@pytest.mark.tier1
@pytest.mark.feature("F3")
def test_powerup_and_mode_config_defaults() -> None:
    from tank_arena.core.config import ModeConfig, PowerUpConfig

    pu = PowerUpConfig()
    assert pu.enabled is True
    assert pu.first_spawn_delay == 5.0
    assert pu.spawn_interval == 10.0
    assert pu.max_on_map == 3
    assert pu.inventory_ttl == 20.0
    assert pu.shotgun.duration == 5.0
    assert pu.shotgun.pellet_count == 3
    assert pu.shotgun.spread_angle_deg == 24.0
    assert pu.shield.duration == 5.0
    assert pu.shield.max_hits == 1
    assert pu.laser.charges == 1
    assert pu.laser.max_length_cells == 12.0
    assert pu.laser.max_bounces == 5
    assert pu.laser.charge_duration == 0.15

    mode = ModeConfig()
    assert mode.mode_id == "free_for_all"
    assert mode.dm_duration_sec == 180.0
    assert mode.dm_respawn_delay == 2.0
    assert mode.dm_respawn_invuln == 1.5
    assert mode.ffa_num_rounds == 5
    assert mode.ffa_round_duration_sec == 120.0
    assert mode.ffa_win_weight == 2.0
    assert mode.ffa_kill_weight == 1.0
    assert mode.ffa_placement_points == {}
    assert mode.ffa_suicide_weight == 0.0
    assert mode.ffa_flood_window_sec == 60.0
    assert mode.ffa_flood_warning_sec == 8.0
    assert mode.ffa_final_showdown_window_sec == 10.0
    assert mode.ffa_final_showdown_bullet_speed_mult == 1.3
    assert mode.ffa_final_showdown_refill_mult == 0.5
    assert mode.ffa_flood_wave_safe_ratios == [0.70, 0.40, 0.20, 0.10]


@pytest.mark.tier1
@pytest.mark.feature("F3")
def test_core_types_world_state_and_phase3_hooks() -> None:
    from tank_arena.core.types import (
        ObjectiveState,
        ScoreboardColumn,
        TankState,
        WallSegment,
        WorldState,
        ZoneState,
    )

    wall = WallSegment(x1=0.0, y1=0.0, x2=100.0, y2=0.0, is_inner=True, wall_type="destructible", hp=3)
    tank = TankState(id="t1", name="Alpha", team_id="blue")
    zone = ZoneState(id="z1", zone_type="bomb_site", x=150.0, y=150.0, radius=40.0, team_id="red")
    obj = ObjectiveState(id="c4", objective_type="bomb", x=150.0, y=150.0, status="planted", holder_id="t1")
    col = ScoreboardColumn(key="score", label="Score", type="float", primary_sort=True, order="desc")
    world = WorldState(
        cols=7,
        rows=5,
        cell_size=100.0,
        walls=[wall],
        tanks={"t1": tank},
        zones=[zone],
        objectives=[obj],
    )

    assert world.walls[0].wall_type == "destructible"
    assert world.walls[0].hp == 3
    assert world.tanks["t1"].team_id == "blue"
    assert world.zones[0].zone_type == "bomb_site"
    assert world.objectives[0].status == "planted"
    assert col.primary_sort is True


@pytest.mark.tier1
@pytest.mark.feature("F3")
def test_step_result_snapshot_and_game_event_to_dict() -> None:
    from tank_arena.core.types import GameEvent, StepResult

    ev = GameEvent(type="kill", tick=120, elapsed=2.0, data={"killer_id": "a", "victim_id": "b"})
    assert ev.to_dict() == {
        "type": "kill",
        "tick": 120,
        "elapsed": 2.0,
        "killer_id": "a",
        "victim_id": "b",
    }

    snap = {"tick": 120, "tanks": []}
    step = StepResult(
        tick=120,
        round_index=1,
        elapsed=2.0,
        time_left=88.0,
        final_showdown=False,
        wall_blink=False,
        walls_dissolved=False,
        round_over=False,
        round_winner_id=None,
        match_over=False,
        events=[ev.to_dict()],
        standings=[],
        state_snapshot=snap,
    )
    assert step.snapshot() is snap


@pytest.mark.tier1
@pytest.mark.feature("F3")
def test_core_modules_ast_zero_forbidden_imports_and_clock_calls(backend_dir: Path) -> None:
    core_dir = backend_dir / "tank_arena" / "core"
    py_files = sorted(core_dir.rglob("*.py"))
    assert len(py_files) >= 4

    forbidden_imports = {
        "fastapi",
        "uvicorn",
        "starlette",
        "websockets",
        "asyncio",
        "importlib",
        "time",
        "datetime",
    }
    forbidden_calls = {
        "__import__",
        "import_module",
        "importlib.import_module",
        "time.time",
        "time.monotonic",
        "time.perf_counter",
        "time.sleep",
        "monotonic",
        "perf_counter",
        "datetime.now",
        "datetime.utcnow",
    }

    for py_file in py_files:
        imports, calls = _ast_imports_and_calls(py_file)
        bad_imps = imports & forbidden_imports
        bad_calls = calls & forbidden_calls
        assert not bad_imps, f"Forbidden imports in {py_file}: {sorted(bad_imps)}"
        assert not bad_calls, f"Forbidden clock/import calls in {py_file}: {sorted(bad_calls)}"


@pytest.mark.tier2
@pytest.mark.feature("F3")
def test_physics_config_validation_bounds() -> None:
    from tank_arena.core.config import PhysicsConfig

    assert PhysicsConfig(tank_max_hp=1).tank_max_hp == 1
    assert PhysicsConfig(tank_max_hp=10).tank_max_hp == 10
    assert PhysicsConfig(bullet_max_bounces=0).bullet_max_bounces == 0
    assert PhysicsConfig(fire_cooldown=0.0).fire_cooldown == 0.0

    for kwargs in (
        {"tank_max_hp": 0},
        {"tank_max_hp": 11},
        {"dt": 0.0},
        {"dt": -0.01},
        {"max_ammo": 0},
        {"bullet_max_bounces": -1},
        {"cell_size": 0.0},
        {"forward_speed": 0.0},
    ):
        with pytest.raises(ValidationError):
            PhysicsConfig(**kwargs)


@pytest.mark.tier2
@pytest.mark.feature("F3")
def test_maze_config_validation_bounds_and_preset_sync() -> None:
    from tank_arena.core.config import MazeConfig

    min_cfg = MazeConfig(cols=3, rows=3, loop_ratio=0.0)
    assert (min_cfg.cols, min_cfg.rows, min_cfg.loop_ratio) == (3, 3, 0.0)
    assert MazeConfig(loop_ratio=1.0).loop_ratio == 1.0

    only_rows = MazeConfig(map_size="large", rows=13)
    assert (only_rows.cols, only_rows.rows) == (16, 13)

    for kwargs in (
        {"cols": 2},
        {"rows": 2},
        {"loop_ratio": -0.01},
        {"loop_ratio": 1.01},
        {"map_size": "huge"},
    ):
        with pytest.raises(ValidationError):
            MazeConfig(**kwargs)


@pytest.mark.tier2
@pytest.mark.feature("F3")
def test_mode_and_powerup_config_validation_bounds() -> None:
    from tank_arena.core.config import ModeConfig, PowerUpConfig

    assert ModeConfig(dm_duration_sec=5.0, ffa_num_rounds=1, ffa_round_duration_sec=5.0).ffa_num_rounds == 1
    assert ModeConfig(dm_duration_sec=3600.0, ffa_num_rounds=600, ffa_round_duration_sec=600.0).ffa_num_rounds == 600
    assert ModeConfig(ffa_flood_wave_safe_ratios=[1.0]).ffa_flood_wave_safe_ratios == [1.0]
    assert ModeConfig(ffa_flood_wave_safe_ratios=[]).ffa_flood_wave_safe_ratios == [0.70, 0.40, 0.20, 0.10]
    assert PowerUpConfig(max_on_map=0, first_spawn_delay=0.0).max_on_map == 0

    for kwargs in (
        {"dm_duration_sec": 4.9},
        {"dm_duration_sec": 3600.1},
        {"ffa_num_rounds": 0},
        {"ffa_num_rounds": 601},
        {"ffa_round_duration_sec": 4.9},
        {"ffa_round_duration_sec": 600.1},
        {"ffa_flood_wave_safe_ratios": [0.0]},
        {"ffa_flood_wave_safe_ratios": [1.01]},
        {"ffa_poison_damage": 0},
    ):
        with pytest.raises(ValidationError):
            ModeConfig(**kwargs)


@pytest.mark.tier2
@pytest.mark.feature("F3")
def test_match_config_json_roundtrip_with_participants() -> None:
    from tank_arena.core.config import MatchConfig, MazeConfig, ModeConfig, ParticipantConfig, PhysicsConfig

    cfg = MatchConfig(
        physics=PhysicsConfig(tank_max_hp=5, self_damage_enabled=False),
        maze=MazeConfig(map_size="large", loop_ratio=0.35),
        mode=ModeConfig(mode_id="deathmatch", dm_duration_sec=120.0),
        participants=[
            ParticipantConfig(id="p1", name="Player 1", role="human_p1", team_id="alpha"),
            ParticipantConfig(id="b1", name="专家", role="bot", bot_id="expert", team_id="beta"),
        ],
    )
    dumped = cfg.model_dump_json()
    restored = MatchConfig.model_validate_json(dumped)
    assert restored == cfg
    assert restored.physics.tank_max_hp == 5
    assert restored.maze.cols == 16
    assert restored.maze.rows == 11
    assert restored.participants[0].team_id == "alpha"


@pytest.mark.tier2
@pytest.mark.feature("F3")
def test_core_dataclass_mutable_default_isolation() -> None:
    from tank_arena.core.types import TankState, WorldState

    t1 = TankState(id="t1", name="T1")
    t2 = TankState(id="t2", name="T2")
    assert t1.buffs is not t2.buffs

    w1 = WorldState(cols=7, rows=5, cell_size=100.0)
    w2 = WorldState(cols=7, rows=5, cell_size=100.0)
    assert w1.walls is not w2.walls
    assert w1.tanks is not w2.tanks
    assert w1.zones is not w2.zones
    assert w1.objectives is not w2.objectives


@pytest.mark.tier2
@pytest.mark.feature("F3")
def test_wall_segment_and_tank_state_phase3_boundaries() -> None:
    from tank_arena.core.types import TankState, WallSegment

    solid = WallSegment(x1=0.0, y1=0.0, x2=100.0, y2=0.0)
    assert solid.is_inner is False
    assert solid.wall_type == "solid"
    assert solid.hp is None

    destructible = WallSegment(x1=100.0, y1=0.0, x2=100.0, y2=100.0, is_inner=True, wall_type="destructible", hp=0)
    assert destructible.wall_type == "destructible"
    assert destructible.hp == 0

    tank = TankState(id="x", name="X", team_id=None, hp=1, max_hp=1)
    assert tank.team_id is None
    assert tank.eliminated_order is None

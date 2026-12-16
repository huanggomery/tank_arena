from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tank_arena.cli.main import main as cli_main
from tank_arena.controllers import BotGuard, discover_bots, find_repo_root, load_bot_instance
from tank_arena.core.config import MatchConfig, ModeConfig, ParticipantConfig
from tank_arena.core.engine import SimulationEngine
from tank_arena.replay import run_headless_match
from tank_arena.sdk import Action, BaseBot, Observation
from tank_arena.server import create_app


class _SlowBot(BaseBot):
    name = "slow_bot"

    def act(self, obs: Observation) -> Action:
        time.sleep(0.08)
        return Action(move=1)


class _CrashBot(BaseBot):
    name = "crash_bot"

    def act(self, obs: Observation) -> Action:
        raise RuntimeError("boom!")


def test_bot_guard_timeout_and_exception_isolation() -> None:
    cfg = MatchConfig(
        participants=[
            ParticipantConfig(id="p1", name="P1", role="bot"),
            ParticipantConfig(id="p2", name="P2", role="bot"),
        ]
    )
    eng = SimulationEngine(cfg, seed=1)
    obs1 = eng.get_observation("p1")
    obs2 = eng.get_observation("p2")

    slow_guard = BotGuard("p1", _SlowBot(), timeout_ms=15.0)
    crash_guard = BotGuard("p2", _CrashBot(), timeout_ms=15.0)
    try:
        t0 = time.perf_counter()
        a1 = slow_guard.act(obs1)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        assert a1 == Action()
        assert slow_guard.timeout_count >= 1
        assert dt_ms < 60.0  # Circuit-broken promptly around 15ms

        a2 = crash_guard.act(obs2)
        assert a2 == Action()
        assert crash_guard.error_count == 1
        assert any(e["kind"] == "exception" for e in crash_guard.errors)
    finally:
        slow_guard.close()
        crash_guard.close()


def test_headless_match_writes_replay_json() -> None:
    repo_root = find_repo_root()
    cfg = MatchConfig(
        mode=ModeConfig(mode_id="free_for_all", ffa_num_rounds=2, ffa_round_duration_sec=10.0),
        participants=[
            ParticipantConfig(id="n1", name="新手", role="bot", bot_id="baseline_novice"),
            ParticipantConfig(id="e1", name="星弧", role="bot", bot_id="baseline_nova"),
            ParticipantConfig(id="m1", name="高手", role="bot", bot_id="baseline_master"),
        ],
    )
    res = run_headless_match(cfg, seed=7, repo_root=repo_root, save_replay=True)
    assert res["rounds_played"] == 2
    assert res["replay_path"] is not None
    rp = Path(res["replay_path"])
    fp = rp.with_name(rp.name.replace(".replay.json", ".frames.json.gz"))
    try:
        assert rp.is_file()
        assert fp.is_file()
        assert fp.stat().st_size > 0

        app = create_app(repo_root=repo_root)
        client = TestClient(app)
        mid = rp.name.removesuffix(".replay.json")
        r_list = client.get("/api/replays")
        assert r_list.status_code == 200
        entry = next((x for x in r_list.json()["replays"] if x["match_id"] == mid), None)
        assert entry is not None
        assert entry["has_frames"] is True
        assert entry["frames_size_bytes"] == fp.stat().st_size

        r_frames = client.get(f"/api/replays/{mid}/frames")
        assert r_frames.status_code == 200
        fdata = r_frames.json()
        assert fdata["version"] == 2
        assert len(fdata["rounds"]) == 2
        assert len(fdata["rounds"][0]["frames"]) > 0
        assert len(fdata["rounds"][0]["map"]["walls"]) > 0

        r_del = client.delete(f"/api/replays/{mid}")
        assert r_del.status_code == 200
        assert r_del.json()["ok"] is True
        assert not rp.exists()
        assert not fp.exists()
        assert client.delete(f"/api/replays/{mid}").status_code == 404
    finally:
        rp.unlink(missing_ok=True)
        fp.unlink(missing_ok=True)


def test_cli_init_contestant_test_local_and_review_matches_cleanup() -> None:
    repo_root = find_repo_root()
    temp_name = "tmp_verify_bot"
    contestant_dir = repo_root / "contestants" / temp_name
    if contestant_dir.exists():
        shutil.rmtree(contestant_dir)

    replays_dir = repo_root / "replays"
    before_replays = set(replays_dir.glob("*.replay.json")) if replays_dir.is_dir() else set()

    try:
        rc = cli_main(["init-contestant", temp_name, "--repo-root", str(repo_root)])
        assert rc == 0

        # Strict dual-mode layout; legacy bot.py must NOT exist
        assert not (contestant_dir / "bot.py").exists()
        for expected_file in (
            "bot_free_for_all.py",
            "bot_deathmatch.py",
            "shared.py",
            "SDK_SPEC.md",
            "game_params.py",
            "arena_physics.py",
            "test_local.py",
            "review_matches.py",
        ):
            assert (contestant_dir / expected_file).is_file(), f"Missing {expected_file}"

        # Verify SDK_SPEC.md structure, configurable ranges, and workspace isolation (no upper-dir leaks)
        spec_text = (contestant_dir / "SDK_SPEC.md").read_text(encoding="utf-8")
        intro_idx = spec_text.index("## 一、游戏介绍")
        task_idx = spec_text.index("## 二、参赛任务说明")
        dev_idx = spec_text.index("## 三、开发指南")
        params_idx = spec_text.index("## 四、正式比赛规则与游戏参数")
        tools_idx = spec_text.index("## 五、本地自测与复盘工具")
        assert intro_idx < task_idx < dev_idx < params_idx < tools_idx
        assert "16 × 11" in spec_text
        assert "180 s" in spec_text
        assert "120 s" in spec_text
        assert "8 s" in spec_text
        assert "--help" in spec_text

        for isolated_file in ("SDK_SPEC.md", "game_params.py", "arena_physics.py"):
            content = (contestant_dir / isolated_file).read_text(encoding="utf-8")
            for forbidden in ("game_config.toml", "backend/", "replays/", "contestants/", "tank_arena/", "arena-cli", "../"):
                assert forbidden not in content, f"{isolated_file} should not reference upper-dir token {forbidden!r}"

        # Verify --help works on contestant scripts
        for script_name in ("test_local.py", "review_matches.py"):
            p_help = subprocess.run(
                [sys.executable, str(contestant_dir / script_name), "--help"],
                cwd=str(contestant_dir),
                capture_output=True,
                text=True,
                check=False,
            )
            assert p_help.returncode == 0, p_help.stderr
            assert "usage:" in p_help.stdout.lower()

        # Verify discovery shows concise '<name>' and mode-specific loading works
        bots = discover_bots(repo_root=repo_root)
        found = [b for b in bots if b["id"] == temp_name]
        assert len(found) == 1
        assert found[0]["name"] == temp_name
        assert found[0]["source"] == "contestant"

        ffa_inst = load_bot_instance(temp_name, mode_id="free_for_all", repo_root=repo_root)
        dm_inst = load_bot_instance(temp_name, mode_id="deathmatch", repo_root=repo_root)
        assert ffa_inst.name == temp_name
        assert dm_inst.name == temp_name
        assert type(ffa_inst).__name__.endswith("FreeForAllBot")
        assert type(dm_inst).__name__.endswith("DeathmatchBot")

        # Run self-play test_local.py (FFA): default writes ONLY to self_test_logs/, NOT global replays/
        p_test = subprocess.run(
            [
                sys.executable,
                str(contestant_dir / "test_local.py"),
                "--mode",
                "free_for_all",
                "--players",
                "3",
                "--rounds",
                "1",
                "--duration",
                "8",
                "--map-size",
                "small",
                "--hp",
                "2",
                "--no-self-damage",
            ],
            cwd=str(contestant_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        assert p_test.returncode == 0, p_test.stderr
        assert "bot_free_for_all.py" in p_test.stdout
        assert "[Bot Runtime Health & Latency]" in p_test.stdout

        logs_dir = contestant_dir / "self_test_logs"
        assert logs_dir.is_dir()
        assert len(list(logs_dir.glob("*.json"))) == 1
        mid_replays = set(replays_dir.glob("*.replay.json")) if replays_dir.is_dir() else set()
        assert mid_replays == before_replays, "Default self-test must not pollute global replays/"

        # Run self-play test_local.py (DM) with custom cols/rows + --save-replay
        p_dm = subprocess.run(
            [
                sys.executable,
                str(contestant_dir / "test_local.py"),
                "--mode",
                "deathmatch",
                "--players",
                "2",
                "--duration",
                "6",
                "--cols",
                "5",
                "--rows",
                "4",
                "--save-replay",
            ],
            cwd=str(contestant_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        assert p_dm.returncode == 0, p_dm.stderr
        assert "bot_deathmatch.py" in p_dm.stdout
        assert len(list(logs_dir.glob("*.json"))) == 2
        after_save_replays = set(replays_dir.glob("*.replay.json")) if replays_dir.is_dir() else set()
        assert len(after_save_replays - before_replays) == 1

        # Run review_matches.py (--list, --latest, --round 1 --timeline)
        for flag_args in (["--list"], ["--latest"], ["--latest", "--round", "1", "--timeline"]):
            p_rev = subprocess.run(
                [sys.executable, str(contestant_dir / "review_matches.py"), *flag_args],
                cwd=str(contestant_dir),
                capture_output=True,
                text=True,
                check=False,
            )
            assert p_rev.returncode == 0, f"{flag_args} failed: {p_rev.stderr}"
    finally:
        if contestant_dir.exists():
            shutil.rmtree(contestant_dir)
        after_replays = set(replays_dir.glob("*.replay.json")) if replays_dir.is_dir() else set()
        for rp in after_replays - before_replays:
            rp.unlink(missing_ok=True)
            rp.with_name(rp.name.replace(".replay.json", ".frames.json.gz")).unlink(missing_ok=True)


def test_strict_mode_loading_no_bot_py_fallback_and_module_isolation() -> None:
    import pytest

    repo_root = find_repo_root()
    legacy_dir = repo_root / "contestants" / "tmp_legacy_only"
    alpha_dir = repo_root / "contestants" / "tmp_iso_alpha"
    beta_dir = repo_root / "contestants" / "tmp_iso_beta"
    for d in (legacy_dir, alpha_dir, beta_dir):
        if d.exists():
            shutil.rmtree(d)

    try:
        # 1. Directory with only bot.py must NOT be discovered and must raise FileNotFoundError
        legacy_dir.mkdir(parents=True, exist_ok=True)
        (legacy_dir / "bot.py").write_text(
            "from tank_arena_sdk import Action, BaseBot, Observation\n"
            "class Legacy(BaseBot):\n"
            "    def act(self, obs: Observation) -> Action: return Action()\n",
            encoding="utf-8",
        )
        discovered_ids = {b["id"] for b in discover_bots(repo_root=repo_root)}
        assert "tmp_legacy_only" not in discovered_ids
        with pytest.raises(FileNotFoundError):
            load_bot_instance("tmp_legacy_only", mode_id="free_for_all", repo_root=repo_root)

        # 2. Two contestants importing their own sibling shared.py must stay completely isolated
        for name, d, tag in (
            ("tmp_iso_alpha", alpha_dir, "ALPHA_SECRET"),
            ("tmp_iso_beta", beta_dir, "BETA_SECRET"),
        ):
            d.mkdir(parents=True, exist_ok=True)
            (d / "shared.py").write_text(f'TAG = "{tag}"\n', encoding="utf-8")
            bot_code = (
                "from shared import TAG\n"
                "from tank_arena_sdk import Action, BaseBot, Observation\n"
                "class IsoBot(BaseBot):\n"
                f'    name = "{name}"\n'
                "    def __init__(self):\n"
                "        self.tag = TAG\n"
                "    def act(self, obs: Observation) -> Action:\n"
                "        return Action()\n"
            )
            (d / "bot_free_for_all.py").write_text(bot_code, encoding="utf-8")
            (d / "bot_deathmatch.py").write_text(bot_code, encoding="utf-8")

        b_alpha = load_bot_instance("tmp_iso_alpha", mode_id="free_for_all", repo_root=repo_root)
        b_beta = load_bot_instance("tmp_iso_beta", mode_id="free_for_all", repo_root=repo_root)
        assert getattr(b_alpha, "tag") == "ALPHA_SECRET"
        assert getattr(b_beta, "tag") == "BETA_SECRET"
    finally:
        for d in (legacy_dir, alpha_dir, beta_dir):
            if d.exists():
                shutil.rmtree(d)


def test_sync_contestants_updates_managed_files_preserving_strategy(tmp_path: Path) -> None:
    repo_root = find_repo_root()
    temp_name = "tmp_sync_bot"
    contestant_dir = repo_root / "contestants" / temp_name
    if contestant_dir.exists():
        shutil.rmtree(contestant_dir)

    custom_toml = tmp_path / "sync_override.toml"
    custom_toml.write_text(
        """
[physics]
forward_speed = 222.0
bullet_speed = 333.0
max_ammo = 9
tank_radius = 16.0

[mode]
ffa_flood_window_sec = 40.0
dm_duration_sec = 240.0
""",
        encoding="utf-8",
    )

    try:
        assert cli_main(["init-contestant", temp_name, "--repo-root", str(repo_root)]) == 0

        # Modify contestant-owned strategy files
        custom_ffa = "# MY CUSTOM FFA STRATEGY\n" + (contestant_dir / "bot_free_for_all.py").read_text(encoding="utf-8")
        custom_dm = "# MY CUSTOM DM STRATEGY\n" + (contestant_dir / "bot_deathmatch.py").read_text(encoding="utf-8")
        custom_shared = "# MY CUSTOM SHARED\nVALUE = 99\n"
        (contestant_dir / "bot_free_for_all.py").write_text(custom_ffa, encoding="utf-8")
        (contestant_dir / "bot_deathmatch.py").write_text(custom_dm, encoding="utf-8")
        (contestant_dir / "shared.py").write_text(custom_shared, encoding="utf-8")

        # Dry-run should not change game_params.py
        before_params = (contestant_dir / "game_params.py").read_text(encoding="utf-8")
        rc_dry = cli_main(
            [
                "sync-contestants",
                "--names",
                temp_name,
                "--config",
                str(custom_toml),
                "--repo-root",
                str(repo_root),
                "--dry-run",
            ]
        )
        assert rc_dry == 0
        assert (contestant_dir / "game_params.py").read_text(encoding="utf-8") == before_params

        # Real sync updates managed files from custom_toml while preserving user strategy files
        rc_sync = cli_main(
            [
                "sync-contestants",
                "--names",
                temp_name,
                "--config",
                str(custom_toml),
                "--repo-root",
                str(repo_root),
            ]
        )
        assert rc_sync == 0

        spec_text = (contestant_dir / "SDK_SPEC.md").read_text(encoding="utf-8")
        params_text = (contestant_dir / "game_params.py").read_text(encoding="utf-8")
        assert "222 px/s" in spec_text
        assert "333 px/s" in spec_text
        assert "40 s" in spec_text
        assert "240 s" in spec_text
        assert "forward_speed: float = 222.0" in params_text
        assert "bullet_speed: float = 333.0" in params_text
        assert "max_ammo: int = 9" in params_text
        assert "tank_radius: float = 16.0" in params_text

        # User-owned files MUST remain untouched
        assert (contestant_dir / "bot_free_for_all.py").read_text(encoding="utf-8") == custom_ffa
        assert (contestant_dir / "bot_deathmatch.py").read_text(encoding="utf-8") == custom_dm
        assert (contestant_dir / "shared.py").read_text(encoding="utf-8") == custom_shared
    finally:
        if contestant_dir.exists():
            shutil.rmtree(contestant_dir)


def test_fastapi_rest_and_websocket_integration() -> None:
    repo_root = find_repo_root()
    app = create_app(repo_root=repo_root)
    client = TestClient(app)

    r_modes = client.get("/api/modes")
    assert r_modes.status_code == 200
    mode_ids = {m["id"] for m in r_modes.json()["modes"]}
    assert {"free_for_all", "deathmatch"}.issubset(mode_ids)

    r_pu = client.get("/api/powerups")
    assert r_pu.status_code == 200
    pu_ids = {p["id"] for p in r_pu.json()["powerups"]}
    assert {"shotgun", "shield", "laser"}.issubset(pu_ids)

    r_bots = client.get("/api/bots")
    assert r_bots.status_code == 200
    assert len(r_bots.json()["bots"]) >= 3

    payload = {
        "physics": {"tank_max_hp": 2, "self_damage_enabled": True},
        "maze": {"map_size": "small"},
        "powerups": {"enabled": True},
        "mode": {"mode_id": "free_for_all", "ffa_num_rounds": 1, "ffa_round_duration_sec": 30},
        "participants": [
            {"id": "p1", "name": "P1", "role": "human_p1", "color": "#dc2626", "bot_id": None},
            {"id": "p2", "name": "P2", "role": "human_p2", "color": "#d97706", "bot_id": None},
            {"id": "b1", "name": "星弧", "role": "bot", "color": "#16a34a", "bot_id": "nova"},
        ],
    }
    r_create = client.post("/api/matches", json=payload)
    assert r_create.status_code == 200
    created = r_create.json()
    match_id = created["match_id"]
    ws_url = created["ws_url"]

    with client.websocket_connect(ws_url) as ws:
        init_msg = ws.receive_json()
        assert init_msg["type"] == "init"
        assert init_msg["match_id"] == match_id
        assert init_msg["map"]["cols"] == 10

        ws.send_json({"type": "input", "player": "p1", "move": 1, "turn": 0, "fire": True, "use_item": True})
        ws.send_json({"type": "input", "player": "p2", "move": 0, "turn": 1, "fire": False, "use_item": False})
        ws.send_json({"type": "control", "action": "pause"})
        state_msg = ws.receive_json()
        assert state_msg["type"] == "state"
        assert len(state_msg["tanks"]) == 3

    r_ctrl = client.post(f"/api/matches/{match_id}/control", json={"action": "resume"})
    assert r_ctrl.status_code == 200
    assert r_ctrl.json()["paused"] is False


def test_deathmatch_all_dead_with_powerups_and_full_frames() -> None:
    """Regression: full-frame recording must handle powerup spawns & all tanks dead in DM."""
    from tank_arena.core.config import PowerUpConfig

    cfg = MatchConfig(
        mode=ModeConfig(mode_id="deathmatch", dm_duration_sec=10.0, dm_respawn_delay=1.0),
        powerups=PowerUpConfig(enabled=True, first_spawn_delay=0.1, spawn_interval=0.5),
        participants=[
            ParticipantConfig(id="e1", name="新手", role="bot", bot_id="baseline_novice"),
            ParticipantConfig(id="m1", name="m1", role="bot", bot_id="baseline_master"),
        ],
    )
    res = run_headless_match(cfg, seed=3, save_replay=False)
    assert res["rounds_played"] == 1


def test_root_game_config_toml_loads_and_matches_defaults() -> None:
    import tomllib
    from tank_arena.core.config import find_game_config_path, load_match_config

    repo_root = find_repo_root()
    cfg_path = find_game_config_path(repo_root=repo_root)
    assert cfg_path is not None and cfg_path.name == "game_config.toml"

    with cfg_path.open("rb") as fh:
        raw = tomllib.load(fh)

    loaded = load_match_config(repo_root=repo_root)
    assert loaded.physics.forward_speed == raw["physics"]["forward_speed"]
    assert loaded.physics.turn_speed == raw["physics"]["turn_speed"]
    assert loaded.physics.bullet_speed == raw["physics"]["bullet_speed"]
    assert loaded.physics.bullet_lifetime == raw["physics"]["bullet_lifetime"]
    assert loaded.physics.max_ammo == raw["physics"]["max_ammo"]
    assert loaded.physics.fire_cooldown == raw["physics"]["fire_cooldown"]
    assert loaded.physics.ammo_refill_interval == raw["physics"]["ammo_refill_interval"]
    assert loaded.powerups.enabled == raw["powerups"]["enabled"]
    assert loaded.mode.ffa_flood_window_sec == raw["mode"]["ffa_flood_window_sec"]
    assert loaded.mode.ffa_flood_wave_safe_ratios == sorted(
        raw["mode"]["ffa_flood_wave_safe_ratios"], reverse=True
    )
    assert loaded.mode.ffa_final_showdown_window_sec == raw["mode"]["ffa_final_showdown_window_sec"]
    assert loaded.mode.ffa_win_weight == raw["mode"]["ffa_win_weight"]
    assert loaded.mode.ffa_kill_weight == raw["mode"]["ffa_kill_weight"]
    assert loaded.mode.ffa_suicide_weight == raw["mode"]["ffa_suicide_weight"]
    assert loaded.mode.ffa_placement_points == {}
    assert loaded.replay_keyframe_interval == raw["replay"]["replay_keyframe_interval"]


def test_custom_toml_config_server_and_cli_merge(tmp_path: Path) -> None:
    from tank_arena.core.config import load_match_config

    custom_toml = tmp_path / "custom_game_config.toml"
    custom_toml.write_text(
        """
[physics]
forward_speed = 210.0
backward_speed = 130.0
turn_speed = 4.2
bullet_speed = 320.0
bullet_lifetime = 4.5
max_ammo = 8
fire_cooldown = 0.15
ammo_refill_interval = 0.9

[powerups]
enabled = false
first_spawn_delay = 2.0
spawn_interval = 6.0
max_on_map = 5

[powerups.shotgun]
enabled = true
duration = 12.0
pellet_count = 5
spread_angle_deg = 32.0

[powerups.laser]
charge_duration = 0.45

[mode]
ffa_flood_window_sec = 30.0
ffa_flood_warning_sec = 3.5
ffa_flood_wave_safe_ratios = [0.75, 0.55, 0.40]
ffa_poison_tick_interval = 0.25
ffa_poison_damage = 2
ffa_final_showdown_window_sec = 12.0
ffa_final_showdown_blink_sec = 1.5
""",
        encoding="utf-8",
    )

    loaded = load_match_config(config_path=custom_toml)
    assert loaded.physics.forward_speed == 210.0
    assert loaded.physics.backward_speed == 130.0
    assert loaded.physics.turn_speed == 4.2
    assert loaded.physics.bullet_speed == 320.0
    assert loaded.physics.bullet_lifetime == 4.5
    assert loaded.physics.max_ammo == 8
    assert loaded.physics.fire_cooldown == 0.15
    assert loaded.physics.ammo_refill_interval == 0.9
    assert loaded.powerups.enabled is False
    assert loaded.powerups.shotgun.duration == 12.0
    assert loaded.powerups.shotgun.pellet_count == 5
    assert loaded.powerups.laser.charge_duration == 0.45
    assert loaded.mode.ffa_flood_window_sec == 30.0
    assert loaded.mode.ffa_flood_warning_sec == 3.5
    assert loaded.mode.ffa_flood_wave_safe_ratios == [0.75, 0.55, 0.40]
    assert loaded.mode.ffa_poison_tick_interval == 0.25
    assert loaded.mode.ffa_poison_damage == 2

    repo_root = find_repo_root()
    app = create_app(repo_root=repo_root, config_path=custom_toml)
    client = TestClient(app)

    r_cfg = client.get("/api/config")
    assert r_cfg.status_code == 200
    assert r_cfg.json()["config"]["physics"]["forward_speed"] == 210.0
    assert r_cfg.json()["config"]["powerups"]["enabled"] is False

    from tank_arena.powerups import PowerUpRegistry

    assert PowerUpRegistry.enabled_items(loaded.powerups) == []

    r_pu = client.get("/api/powerups")
    assert r_pu.status_code == 200
    pu_by_id = {p["id"]: p for p in r_pu.json()["powerups"]}
    assert pu_by_id["shotgun"]["defaults"]["duration"] == 12.0
    assert pu_by_id["shotgun"]["defaults"]["pellet_count"] == 5

    # Partial UI payload should merge onto custom_toml without clobbering infrequent fields
    r_match = client.post(
        "/api/matches",
        json={
            "config": {
                "physics": {"tank_max_hp": 3, "self_damage_enabled": False},
                "maze": {"map_size": "medium"},
                "mode": {"mode_id": "free_for_all", "ffa_num_rounds": 2, "ffa_round_duration_sec": 45},
                "participants": [
                    {"id": "e1", "name": "星弧", "role": "bot", "color": "#16a34a", "bot_id": "nova"},
                    {"id": "m1", "name": "高手", "role": "bot", "color": "#2563eb", "bot_id": "master"},
                ],
            },
            "seed": 11,
            "save_replay": False,
        },
    )
    assert r_match.status_code == 200
    mcfg = r_match.json()["config"]
    assert mcfg["physics"]["tank_max_hp"] == 3
    assert mcfg["physics"]["self_damage_enabled"] is False
    assert mcfg["physics"]["forward_speed"] == 210.0
    assert mcfg["physics"]["max_ammo"] == 8
    assert mcfg["maze"]["cols"] == 13
    assert mcfg["maze"]["rows"] == 9
    assert mcfg["powerups"]["enabled"] is False
    assert mcfg["mode"]["ffa_flood_window_sec"] == 30.0
    assert mcfg["mode"]["ffa_flood_wave_safe_ratios"] == [0.75, 0.55, 0.40]

    rc = cli_main(
        [
            "run",
            "--config",
            str(custom_toml),
            "--rounds",
            "1",
            "--duration",
            "5",
            "--no-save",
            "--repo-root",
            str(repo_root),
        ]
    )
    assert rc == 0


def test_builtin_discovery_aliases_and_runtime() -> None:
    from tank_arena.bots import BUILTIN_BOTS, MasterBot, NovaBot, NoviceBot, ZenithBot

    expected = [
        ("baseline_novice", "新手", NoviceBot),
        ("baseline_master", "高手", MasterBot),
        ("baseline_nova", "星弧", NovaBot),
        ("baseline_zenith", "天顶", ZenithBot),
    ]
    discovered = [b for b in discover_bots() if b["source"] == "builtin"]
    assert [(b["id"], b["name"]) for b in discovered] == [(k, n) for k, n, _ in expected]
    assert list(BUILTIN_BOTS) == [k for k, _, _ in expected]
    for bot_id, name, cls in expected:
        for alias in (bot_id, name, bot_id.removeprefix("baseline_")):
            assert isinstance(load_bot_instance(alias, mode_id="free_for_all"), cls)
            if cls in (NoviceBot, MasterBot):
                assert isinstance(load_bot_instance(alias, mode_id="deathmatch"), cls)
    for removed in ("expert", "专家", "baseline_expert"):
        with pytest.raises(KeyError):
            load_bot_instance(removed, mode_id="free_for_all")

    for mode_id, roster in (("free_for_all", expected), ("deathmatch", expected[:2])):
        cfg = MatchConfig(
            mode=ModeConfig(
                mode_id=mode_id, ffa_num_rounds=2, ffa_round_duration_sec=5, dm_duration_sec=5,
            ),
            participants=[
                ParticipantConfig(id=key, name=name, role="bot", bot_id=key)
                for key, name, _ in roster
            ],
        )
        result = run_headless_match(cfg, seed=17, save_replay=False)
        assert result["rounds_played"] == (2 if mode_id == "free_for_all" else 1)
        assert set(result["bot_errors"]) == {key for key, _, _ in roster}
        for stats in result["bot_errors"].values():
            assert stats["step_count"] > 0
            assert stats["timeout_count"] == stats["error_count"] == 0, stats


@pytest.mark.parametrize(("key", "name"), [("baseline_nova", "星弧"), ("baseline_zenith", "天顶")])
def test_free_for_all_only_bots_rejected_in_deathmatch(key: str, name: str) -> None:
    app = create_app()
    client = TestClient(app)
    bots = {b["id"]: b for b in client.get("/api/bots").json()["bots"]}
    assert bots[key]["supported_modes"] == ["free_for_all"]
    for alias in (key, name, key.removeprefix("baseline_")):
        with pytest.raises(ValueError, match=name + ".*仅支持大乱斗"):
            load_bot_instance(alias, mode_id="deathmatch")
        cfg = MatchConfig(
            mode=ModeConfig(mode_id="deathmatch"),
            participants=[
                ParticipantConfig(id="a", name="高手", role="bot", bot_id="baseline_master"),
                ParticipantConfig(id="b", name=name, role="bot", bot_id=alias),
            ],
        )
        with pytest.raises(ValueError, match=name):
            run_headless_match(cfg, save_replay=False)
        response = client.post("/api/matches", json={"config": cfg.model_dump()})
        assert response.status_code == 400
        assert name in response.json()["detail"] and "个人竞技" in response.json()["detail"]
        assert not app.state.sessions


def test_api_match_random_seed_and_restart_variation() -> None:
    repo_root = find_repo_root()
    app = create_app(repo_root=repo_root)
    client = TestClient(app)

    base_config = {
        "maze": {"map_size": "small"},
        "mode": {"mode_id": "free_for_all", "ffa_num_rounds": 1, "ffa_round_duration_sec": 30},
        "participants": [
            {"id": "b1", "name": "新手", "role": "bot", "color": "#dc2626", "bot_id": "baseline_novice"},
            {"id": "b2", "name": "高手", "role": "bot", "color": "#2563eb", "bot_id": "baseline_master"},
        ],
    }

    r1 = client.post("/api/matches", json={"config": base_config, "save_replay": False})
    r2 = client.post("/api/matches", json={"config": base_config, "save_replay": False})
    assert r1.status_code == 200 and r2.status_code == 200
    m1 = r1.json()
    m2 = r2.json()
    assert m1["seed"] != m2["seed"]

    s1 = app.state.sessions[m1["match_id"]]
    s2 = app.state.sessions[m2["match_id"]]
    assert s1.engine.get_map_info()["walls"] != s2.engine.get_map_info()["walls"]

    # Restarting an unseeded match picks a fresh random seed and map
    seed_before = s1.seed
    walls_before = s1.engine.get_map_info()["walls"]
    r_restart = client.post(f"/api/matches/{m1['match_id']}/control", json={"action": "restart"})
    assert r_restart.status_code == 200
    assert s1.seed != seed_before
    assert s1.engine.get_map_info()["walls"] != walls_before

    # Explicit seed remains strictly deterministic
    f1 = client.post("/api/matches", json={"config": base_config, "seed": 2026, "save_replay": False}).json()
    f2 = client.post("/api/matches", json={"config": base_config, "seed": 2026, "save_replay": False}).json()
    assert f1["seed"] == 2026 and f2["seed"] == 2026
    assert (
        app.state.sessions[f1["match_id"]].engine.get_map_info()["walls"]
        == app.state.sessions[f2["match_id"]].engine.get_map_info()["walls"]
    )



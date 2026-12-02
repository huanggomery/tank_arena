from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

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
            ParticipantConfig(id="r1", name="baseline_random", role="bot", bot_id="baseline_random"),
            ParticipantConfig(id="g1", name="baseline_greedy", role="bot", bot_id="baseline_greedy"),
            ParticipantConfig(id="b1", name="baseline_bounce", role="bot", bot_id="baseline_bounce"),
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
        assert fdata["version"] == 1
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

    created_replays: list[Path] = []
    replays_dir = repo_root / "replays"
    before_replays = set(replays_dir.glob("*.replay.json")) if replays_dir.is_dir() else set()

    try:
        rc = cli_main(["init-contestant", temp_name, "--repo-root", str(repo_root)])
        assert rc == 0
        assert (contestant_dir / "bot.py").is_file()
        assert (contestant_dir / "SDK_SPEC.md").is_file()
        assert (contestant_dir / "test_local.py").is_file()
        assert (contestant_dir / "review_matches.py").is_file()

        # Verify discovery shows concise '<name>' and hot-reload works
        bots = discover_bots(repo_root=repo_root)
        found = [b for b in bots if b["id"] == temp_name]
        assert len(found) == 1
        assert found[0]["name"] == temp_name
        assert found[0]["source"] == "contestant"
        inst = load_bot_instance(temp_name, repo_root=repo_root)
        assert inst.name == temp_name

        # Run test_local.py
        p_test = subprocess.run(
            [sys.executable, str(contestant_dir / "test_local.py"), "--rounds", "2", "--duration", "10"],
            cwd=str(contestant_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        assert p_test.returncode == 0, p_test.stderr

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
        created_replays = list(after_replays - before_replays)
        for rp in created_replays:
            rp.unlink(missing_ok=True)
            rp.with_name(rp.name.replace(".replay.json", ".frames.json.gz")).unlink(missing_ok=True)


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
    assert {"rapid_fire", "shield", "laser"}.issubset(pu_ids)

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
            {"id": "b1", "name": "greedy", "role": "bot", "color": "#16a34a", "bot_id": "greedy"},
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
        assert init_msg["map"]["cols"] == 7

        ws.send_json({"type": "input", "player": "p1", "move": 1, "turn": 0, "fire": True})
        ws.send_json({"type": "input", "player": "p2", "move": 0, "turn": 1, "fire": False})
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
            ParticipantConfig(id="g1", name="g1", role="bot", bot_id="baseline_greedy"),
            ParticipantConfig(id="b1", name="b1", role="bot", bot_id="baseline_bounce"),
        ],
    )
    res = run_headless_match(cfg, seed=3, save_replay=False)
    assert res["rounds_played"] == 1

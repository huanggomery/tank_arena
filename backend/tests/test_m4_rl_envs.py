from __future__ import annotations

import math
from pathlib import Path
import subprocess
import sys
from typing import Any

from gymnasium import spaces
from gymnasium.utils.env_checker import check_env
import numpy as np
from pettingzoo.test import parallel_api_test
import pytest

from tank_arena.cli.main import main as cli_main
from tank_arena.cli.scaffold import (
    MANAGED_FILES,
    RL_GUIDE_FILENAME,
    RL_MANAGED_FILES,
    RL_USER_STARTER_FILES,
    sync_contestants,
)
from tank_arena.controllers import BotGuard, discover_bots, load_bot_instance
from tank_arena.core.config import MatchConfig, MazeConfig, ModeConfig, ParticipantConfig
from tank_arena.core.engine import SimulationEngine
from tank_arena.core.types import HeldItemState
from tank_arena.rl import (
    BaseObservationEncoder,
    BaseRewardCalculator,
    CallableObservationEncoder,
    DiscreteActionAdapter,
    MultiDiscreteActionAdapter,
    NoopBot,
    OpponentSlot,
    RLBotAdapter,
    RawActionAdapter,
    RawActionSpace,
    RawObservationSpace,
    RewardContext,
    TankArenaGymEnv,
    TankArenaParallelEnv,
    Transition,
    collect_bot_rollouts,
    compute_action_availability,
    iter_bot_transitions,
    resolve_action_adapter,
    resolve_opponent,
)
from tank_arena.sdk import Action, Observation


class _MinimalTestEncoder(BaseObservationEncoder):
    """Minimal user-defined encoder used ONLY inside tests to verify custom hook plumbing."""

    def __init__(self) -> None:
        self._space = spaces.Box(low=-1e4, high=1e4, shape=(8,), dtype=np.float32)
        self.reset_calls: int = 0

    @property
    def observation_space(self) -> spaces.Box:
        return self._space

    def reset(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        self.reset_calls += 1

    def encode(self, obs: Observation) -> np.ndarray:
        st = obs.self_tank
        return np.array(
            [
                st.x,
                st.y,
                math.cos(st.angle),
                math.sin(st.angle),
                float(st.speed),
                float(st.hp),
                float(st.ammo),
                1.0 if st.alive else 0.0,
            ],
            dtype=np.float32,
        )


class _EventCountingReward(BaseRewardCalculator):
    """Minimal stateful custom reward calculator for tests."""

    def __init__(self) -> None:
        self.reset_calls: int = 0
        self.seen_event_types: list[str] = []

    def reset(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        self.reset_calls += 1

    def __call__(self, ctx: RewardContext) -> float:
        reward = 0.0
        for ev in ctx.events:
            self.seen_event_types.append(ev["type"])
            if ev["type"] == "tank_killed":
                if ev.get("killer_id") == ctx.agent_id and ev.get("victim_id") != ctx.agent_id:
                    reward += 1.0
                if ev.get("victim_id") == ctx.agent_id:
                    reward -= 1.0
            elif ev["type"] == "bullet_fired" and ev.get("owner_id") == ctx.agent_id:
                reward += 0.01
        return reward


def _small_ffa_overrides(duration: float = 15.0, num_rounds: int = 1) -> dict[str, Any]:
    return {
        "maze": {"map_size": "small", "cols": 6, "rows": 5},
        "mode": {
            "mode_id": "free_for_all",
            "ffa_num_rounds": num_rounds,
            "ffa_round_duration_sec": duration,
        },
    }


def _small_dm_overrides(duration: float = 6.0) -> dict[str, Any]:
    return {
        "maze": {"map_size": "small", "cols": 6, "rows": 5},
        "mode": {
            "mode_id": "deathmatch",
            "dm_duration_sec": duration,
            "dm_respawn_delay": 0.2,
            "dm_respawn_invuln": 0.2,
        },
    }


def test_action_adapters_roundtrip_and_availability() -> None:
    md = MultiDiscreteActionAdapter()
    disc = DiscreteActionAdapter()
    raw = RawActionAdapter()

    assert isinstance(resolve_action_adapter("multi_discrete"), MultiDiscreteActionAdapter)
    assert isinstance(resolve_action_adapter("discrete"), DiscreteActionAdapter)
    assert isinstance(resolve_action_adapter("raw"), RawActionAdapter)
    assert isinstance(raw.action_space, RawActionSpace)

    seen_actions: set[tuple[int, int, bool, bool]] = set()
    for idx in range(DiscreteActionAdapter.NUM_ACTIONS):
        act = disc.decode(idx)
        assert disc.encode(act) == idx
        encoded_md = md.encode(act)
        assert md.action_space.contains(encoded_md)
        assert md.decode(encoded_md) == act
        assert raw.decode(act) == act
        assert raw.decode(act.model_dump()) == act
        seen_actions.add((act.move, act.turn, act.fire, act.use_item))
    assert len(seen_actions) == 36

    sampled = raw.action_space.sample()
    assert raw.action_space.contains(sampled)

    with pytest.raises(ValueError):
        disc.decode(-1)
    with pytest.raises(ValueError):
        disc.decode(36)
    with pytest.raises(ValueError):
        md.decode([1, 1])

    # Verify objective action availability flags
    cfg = MatchConfig(
        maze=MazeConfig(cols=5, rows=5),
        participants=[
            ParticipantConfig(id="p0", name="P0"),
            ParticipantConfig(id="p1", name="P1"),
        ],
    )
    eng = SimulationEngine(cfg, seed=1)
    obs = eng.get_observation("p0")
    avail = compute_action_availability(obs)
    assert avail == {
        "alive": True,
        "is_charging": False,
        "can_move": True,
        "can_turn": True,
        "can_fire": True,
        "can_use_item": False,
    }


def test_parallel_laser_visibility_and_action_availability() -> None:
    # 同步检查训练奖励、对战事件和动作掩码，防止绕过观测推断对方蓄力。
    contexts = {}

    def reward(ctx: RewardContext) -> float:
        contexts[ctx.agent_id] = ctx
        return 0.0

    env = TankArenaParallelEnv(num_agents=2, reward_fn=reward)
    try:
        env.reset(seed=7)
        env.engine.world.tanks["p0"].held_item = HeldItemState("laser", 10., 20.)
        obs, _, _, _, infos = env.step({"p0": Action(use_item=True, move=1)})
        assert obs["p0"].self_tank.is_charging_laser
        assert obs["p1"].tanks[0].active_weapon is None
        flags = infos["p0"]["action_availability"]
        assert flags["is_charging"] and flags["can_move"]
        assert not (flags["can_turn"] or flags["can_fire"] or flags["can_use_item"])
        for agent, ctx in contexts.items():
            for events in (ctx.events, ctx.step_result.events, infos[agent]["events"]):
                kinds = {event["type"] for event in events}
                assert ("laser_charging" in kinds) == (agent == "p0")
                assert ("powerup_activated" in kinds) == (agent == "p0")
        assert set(contexts) == {"p0", "p1"}
    finally:
        env.close()


def test_parallel_env_pure_objective_defaults() -> None:
    env = TankArenaParallelEnv(
        _small_ffa_overrides(duration=10.0),
        num_agents=3,
        render_mode="ansi",
    )
    assert env.possible_agents == ["p0", "p1", "p2"]
    for a in env.possible_agents:
        assert isinstance(env.observation_space(a), RawObservationSpace)

    obs, infos = env.reset(seed=7)
    assert set(obs.keys()) == {"p0", "p1", "p2"}
    for a in env.agents:
        assert isinstance(obs[a], Observation)
        assert env.observation_space(a).contains(obs[a])
        assert infos[a]["tick"] == 0
        assert infos[a]["alive"] is True
        assert "action_availability" in infos[a]

    ansi = env.render()
    assert isinstance(ansi, str)
    assert "Mode=free_for_all" in ansi

    actions = {a: env.action_space(a).sample() for a in env.agents}
    next_obs, rewards, terms, truncs, step_infos = env.step(actions)
    for a in next_obs:
        assert isinstance(next_obs[a], Observation)
        assert rewards[a] == 0.0
        assert type(rewards[a]) is float
        assert isinstance(terms[a], bool)
        assert isinstance(truncs[a], bool)
        assert step_infos[a]["ticks_elapsed"] == 1

    env_snap = TankArenaParallelEnv(
        _small_ffa_overrides(duration=10.0),
        num_agents=2,
        render_mode="state_dict",
    )
    env_snap.reset(seed=7)
    snap = env_snap.render()
    assert isinstance(snap, dict)
    assert snap["type"] == "state"
    env.close()
    env_snap.close()


def test_parallel_env_pettingzoo_api_compliance() -> None:
    # 1. Multi-agent Free-For-All with MultiDiscrete
    ffa_env = TankArenaParallelEnv(
        _small_ffa_overrides(duration=6.0),
        num_agents=3,
        obs_encoder=_MinimalTestEncoder(),
        reward_fn=_EventCountingReward(),
        action_adapter="multi_discrete",
        max_steps=40,
    )
    parallel_api_test(ffa_env, num_cycles=120)
    ffa_env.close()

    # 2. Free-For-All with Discrete(36) and frame_skip=3
    ffa_disc_env = TankArenaParallelEnv(
        _small_ffa_overrides(duration=6.0),
        num_agents=2,
        obs_encoder=_MinimalTestEncoder(),
        action_adapter="discrete",
        frame_skip=3,
        max_steps=30,
    )
    parallel_api_test(ffa_disc_env, num_cycles=80)
    ffa_disc_env.close()

    # 3. Deathmatch (respawn mode)
    dm_env = TankArenaParallelEnv(
        _small_dm_overrides(duration=5.0),
        num_agents=2,
        obs_encoder=_MinimalTestEncoder(),
        reward_fn=_EventCountingReward(),
        max_steps=40,
    )
    parallel_api_test(dm_env, num_cycles=100)
    dm_env.close()


def test_gym_env_official_check_env() -> None:
    # 1. Free-For-All against built-in baseline_novice (MultiDiscrete)
    ffa_env = TankArenaGymEnv(
        _small_ffa_overrides(duration=6.0),
        opponents=("baseline_novice",),
        obs_encoder=_MinimalTestEncoder(),
        reward_fn=_EventCountingReward(),
        action_adapter="multi_discrete",
        max_steps=40,
    )
    check_env(ffa_env, skip_render_check=True)
    ffa_env.close()

    # 2. Deathmatch against baseline_master (Discrete(36) + frame_skip=2)
    dm_env = TankArenaGymEnv(
        _small_dm_overrides(duration=5.0),
        opponents=("baseline_master",),
        obs_encoder=_MinimalTestEncoder(),
        reward_fn=_EventCountingReward(),
        action_adapter="discrete",
        frame_skip=2,
        max_steps=30,
    )
    check_env(dm_env, skip_render_check=True)
    dm_env.close()


def test_custom_hooks_frame_skip_and_heterogeneous_agents() -> None:
    enc_p0 = _MinimalTestEncoder()
    enc_p1 = CallableObservationEncoder(
        encode_fn=lambda obs: np.array([obs.self_tank.x, obs.self_tank.y], dtype=np.float32),
        observation_space=spaces.Box(low=-1e4, high=1e4, shape=(2,), dtype=np.float32),
    )
    rew_p0 = _EventCountingReward()

    env = TankArenaParallelEnv(
        _small_ffa_overrides(duration=15.0),
        num_agents=2,
        obs_encoder={"p0": enc_p0, "p1": enc_p1},
        reward_fn={"p0": rew_p0, "p1": None},
        action_adapter={"p0": "multi_discrete", "p1": "discrete"},
        frame_skip=4,
        include_raw_obs_in_info=True,
    )

    obs, infos = env.reset(seed=11)
    assert enc_p0.reset_calls == 1
    assert rew_p0.reset_calls == 1
    assert obs["p0"].shape == (8,)
    assert obs["p1"].shape == (2,)
    assert isinstance(infos["p0"]["raw_obs"], Observation)

    # Fire on p0 and verify bullet_fired event is aggregated across frame_skip=4
    next_obs, rewards, terms, truncs, step_infos = env.step(
        {"p0": np.array([1, 1, 1, 0]), "p1": 0}
    )
    assert step_infos["p0"]["ticks_elapsed"] == 4
    assert "bullet_fired" in rew_p0.seen_event_types
    assert rewards["p0"] == pytest.approx(0.01)
    assert rewards["p1"] == 0.0
    assert isinstance(step_infos["p0"]["raw_obs"], Observation)
    env.close()


def test_determinism_and_consecutive_reset_diversity() -> None:
    def rollout_parallel(seed: int) -> list[tuple[float, float, float]]:
        env = TankArenaParallelEnv(_small_ffa_overrides(duration=15.0), num_agents=2, frame_skip=2)
        obs, _ = env.reset(seed=seed)
        traj = [(obs["p0"].self_tank.x, obs["p0"].self_tank.y, obs["p0"].self_tank.angle)]
        for _ in range(15):
            if not env.agents:
                break
            obs, _, _, _, _ = env.step({"p0": [2, 2, 1, 0], "p1": [0, 0, 0, 0]})
            if "p0" in obs:
                traj.append((obs["p0"].self_tank.x, obs["p0"].self_tank.y, obs["p0"].self_tank.angle))
        env.close()
        return traj

    assert rollout_parallel(99) == rollout_parallel(99)

    # Consecutive unseeded resets should produce distinct episodes
    env = TankArenaGymEnv(_small_ffa_overrides(duration=15.0), opponents=("noop",))
    obs_a, _ = env.reset(seed=42)
    obs_b, _ = env.reset()
    obs_c, _ = env.reset()
    pos_a = (obs_a.self_tank.x, obs_a.self_tank.y, obs_a.self_tank.angle)
    pos_b = (obs_b.self_tank.x, obs_b.self_tank.y, obs_b.self_tank.angle)
    pos_c = (obs_c.self_tank.x, obs_c.self_tank.y, obs_c.self_tank.angle)
    assert len({pos_a, pos_b, pos_c}) >= 2
    env.close()


def test_ffa_mid_round_elimination_and_time_draw_semantics() -> None:
    # 1. ParallelEnv: 3-agent FFA mid-round elimination prunes only dead agent
    env = TankArenaParallelEnv(_small_ffa_overrides(duration=20.0), num_agents=3)
    env.reset(seed=5)
    # Directly eliminate p2 via engine damage to deterministically verify mid-round pruning
    env.engine.apply_damage(
        victim=env.engine.world.tanks["p2"],
        attacker_id="p0",
        amount=1,
        source="bullet",
        cause="direct_hit",
    )
    obs, rewards, terms, truncs, infos = env.step(
        {"p0": [1, 1, 0, 0], "p1": [1, 1, 0, 0], "p2": [1, 1, 0, 0]}
    )
    assert set(obs.keys()) == {"p0", "p1", "p2"}
    assert terms["p2"] is True and truncs["p2"] is False
    assert terms["p0"] is False and terms["p1"] is False
    assert env.agents == ["p0", "p1"]

    # 2. Time-limit draw with >= 2 survivors -> truncated=True, terminated=False
    env.engine.world.time_left = env.engine.config.physics.dt * 0.5
    obs2, _, terms2, truncs2, infos2 = env.step({"p0": [1, 1, 0, 0], "p1": [1, 1, 0, 0]})
    assert terms2 == {"p0": False, "p1": False}
    assert truncs2 == {"p0": True, "p1": True}
    assert env.agents == []
    assert "standings" in infos2["p0"]
    # Stepping empty agents returns empty dicts safely
    assert env.step({}) == ({}, {}, {}, {}, {})
    env.close()

    # 3. GymEnv single_round=True: ego death terminates immediately even with 2 opponents alive
    gym_env = TankArenaGymEnv(
        _small_ffa_overrides(duration=20.0),
        opponents=("noop", "noop"),
        single_round=True,
    )
    gym_env.reset(seed=5)
    gym_env.engine.apply_damage(
        victim=gym_env.engine.world.tanks["p0"],
        attacker_id="p1",
        amount=1,
        source="bullet",
        cause="direct_hit",
    )
    _, _, term, trunc, info = gym_env.step([1, 1, 0, 0])
    assert term is True
    assert trunc is False
    assert info["alive"] is False
    gym_env.close()

    # 4. GymEnv single_round=False (2 rounds): ego death in round 1 advances into round 2
    gym_multi = TankArenaGymEnv(
        _small_ffa_overrides(duration=5.0, num_rounds=2),
        opponents=("baseline_master", "baseline_master"),
        single_round=False,
    )
    gym_multi.reset(seed=5)
    gym_multi.engine.apply_damage(
        victim=gym_multi.engine.world.tanks["p0"],
        attacker_id="p1",
        amount=1,
        source="bullet",
        cause="direct_hit",
    )
    next_obs, _, term, trunc, info = gym_multi.step([1, 1, 0, 0])
    assert term is False and trunc is False
    assert gym_multi.engine.world.round_index == 2
    assert isinstance(next_obs, Observation)
    assert next_obs.self_tank.alive is True
    gym_multi.close()


def test_deathmatch_respawn_and_max_steps_truncation() -> None:
    env = TankArenaGymEnv(
        _small_dm_overrides(duration=5.0),
        opponents=("noop",),
        max_steps=25,
    )
    env.reset(seed=3)
    # Kill ego tank; in deathmatch this must NOT terminate the episode
    env.engine.apply_damage(
        victim=env.engine.world.tanks["p0"],
        attacker_id="p1",
        amount=1,
        source="bullet",
        cause="direct_hit",
    )
    obs, rew, term, trunc, info = env.step([1, 1, 0, 0])
    assert term is False
    assert trunc is False
    assert info["alive"] is False

    # Step past dm_respawn_delay (0.2s = 12 ticks) -> ego respawns alive
    respawned = False
    for _ in range(20):
        obs, rew, term, trunc, info = env.step([1, 1, 0, 0])
        if info["alive"]:
            respawned = True
            break
    assert respawned is True

    # Continue until max_steps=25 -> truncated=True, terminated=False
    while not (term or trunc):
        obs, rew, term, trunc, info = env.step([1, 1, 0, 0])
    assert term is False
    assert trunc is True
    env.close()


@pytest.mark.parametrize("key", ["baseline_nova", "baseline_zenith"])
def test_opponent_mode_validation_for_id_class_and_instance(key: str) -> None:
    bot = resolve_opponent(key, mode_id="free_for_all")
    for spec in (key, bot.name, type(bot), bot):
        for factory in (resolve_opponent, OpponentSlot):
            with pytest.raises(ValueError, match=bot.name + ".*仅支持大乱斗"):
                factory(spec, mode_id="deathmatch")


def test_gym_env_opponent_hot_swap_and_resolver() -> None:
    assert isinstance(resolve_opponent("noop", mode_id="free_for_all"), NoopBot)
    assert isinstance(resolve_opponent(None, mode_id="free_for_all"), NoopBot)

    called_custom = 0

    def custom_opp(obs: Observation) -> Action:
        nonlocal called_custom
        called_custom += 1
        return Action(move=1, turn=0, fire=False)

    env = TankArenaGymEnv(
        _small_ffa_overrides(duration=10.0),
        opponents=("noop",),
    )
    env.reset(seed=1)
    env.step([1, 1, 0, 0])

    # Hot-swap to custom callable opponent
    env.set_opponents([custom_opp])
    env.reset(seed=2)
    env.step([1, 1, 0, 0])
    assert called_custom >= 1

    # Hot-swap to RLBotAdapter snapshot opponent
    enc = _MinimalTestEncoder()
    snapshot_bot = RLBotAdapter(
        policy=lambda vec: np.array([2, 1, 0, 0], dtype=np.int64),
        obs_encoder=enc,
        action_adapter="multi_discrete",
        frame_skip=2,
        name="SnapshotV1",
    )
    env.set_opponents([snapshot_bot])
    env.reset(seed=3)
    for _ in range(5):
        env.step([1, 1, 0, 0])
    assert enc.reset_calls == 1
    env.close()


def test_rl_bot_adapter_frame_skip_warmup_and_bot_guard_15ms() -> None:
    enc = _MinimalTestEncoder()
    rng = np.random.default_rng(0)
    w1 = rng.standard_normal((8, 64)).astype(np.float32) * 0.1
    b1 = np.zeros(64, dtype=np.float32)
    w2 = rng.standard_normal((64, 36)).astype(np.float32) * 0.1
    b2 = np.zeros(36, dtype=np.float32)

    class _StatefulNumpyMLP:
        def __init__(self) -> None:
            self.calls = 0
            self.resets = 0

        def reset(self) -> None:
            self.resets += 1

        def __call__(self, x: np.ndarray) -> int:
            self.calls += 1
            h = np.tanh(x @ w1 + b1)
            logits = h @ w2 + b2
            return int(np.argmax(logits))

    policy = _StatefulNumpyMLP()
    hook_calls = 0

    def on_start(map_info: dict[str, Any], cfg: dict[str, Any]) -> None:
        nonlocal hook_calls
        hook_calls += 1

    bot = RLBotAdapter(
        policy=policy,
        obs_encoder=enc,
        action_adapter="discrete",
        frame_skip=3,
        name="NumpyMLPBot",
        on_round_start_hook=on_start,
        warmup_obs=np.zeros(8, dtype=np.float32),
    )
    # Warmup executed once in __init__ and reset policy state
    assert policy.calls == 1
    assert policy.resets == 1

    cfg = MatchConfig(
        maze=MazeConfig(cols=8, rows=6),
        mode=ModeConfig(mode_id="deathmatch", dm_duration_sec=10.0),
        participants=[
            ParticipantConfig(id="rl", name="RLBot"),
            ParticipantConfig(id="m", name="Master", bot_id="baseline_master"),
        ],
    )
    eng = SimulationEngine(cfg, seed=17)
    guard = BotGuard("rl", bot, timeout_ms=15.0)
    master = resolve_opponent("baseline_master", mode_id="deathmatch")
    try:
        map_info = eng.get_map_info()
        cfg_dict = eng.config.model_dump()
        guard.on_round_start(map_info, cfg_dict, round_index=1)
        master.on_round_start(map_info, cfg_dict)

        assert enc.reset_calls == 1
        assert policy.resets == 2
        assert hook_calls == 1

        policy_calls_before = policy.calls
        alive_ticks = 0
        for _ in range(90):
            acts: dict[str, Action] = {}
            if eng.world.tanks["rl"].alive:
                acts["rl"] = guard.act(eng.get_observation("rl"))
                alive_ticks += 1
            else:
                acts["rl"] = Action()
            if eng.world.tanks["m"].alive:
                acts["m"] = master.act(eng.get_observation("m"))
            else:
                acts["m"] = Action()
            eng.step(acts, build_snapshot=False)

        stats = guard.stats_dict()
        assert stats["timeout_count"] == 0
        assert stats["error_count"] == 0
        assert stats["max_ms"] < 15.0
        # Because frame_skip=3, policy should be invoked roughly ceil(alive_ticks / 3) times
        assert policy.calls - policy_calls_before <= (alive_ticks + 2) // 3
    finally:
        guard.close()


def test_engine_wall_view_cache_consistency_across_final_showdown() -> None:
    cfg = MatchConfig(
        maze=MazeConfig(cols=6, rows=5),
        mode=ModeConfig(
            mode_id="free_for_all",
            ffa_num_rounds=2,
            ffa_round_duration_sec=20.0,
            ffa_flood_window_sec=15.0,
            ffa_flood_warning_sec=2.0,
            ffa_final_showdown_window_sec=5.0,
            ffa_final_showdown_blink_sec=1.0,
        ),
        participants=[
            ParticipantConfig(id="p0", name="P0"),
            ParticipantConfig(id="p1", name="P1"),
        ],
    )
    eng = SimulationEngine(cfg, seed=12)

    def raw_wall_tuples() -> list[tuple[float, float, float, float, str]]:
        return [(w.x1, w.y1, w.x2, w.y2, w.wall_type) for w in eng.world.walls]

    def obs_wall_tuples() -> list[tuple[float, float, float, float, str]]:
        obs = eng.get_observation("p0")
        return [(w.x1, w.y1, w.x2, w.y2, w.wall_type) for w in obs.walls]

    assert obs_wall_tuples() == raw_wall_tuples()

    # Advance past FINAL SHOWDOWN trigger where inner walls dissolve and boundary walls spawn
    eng.world.time_left = 4.9
    eng.step({"p0": Action(), "p1": Action()}, build_snapshot=False)
    assert eng.world.walls_dissolved is True
    assert obs_wall_tuples() == raw_wall_tuples()

    # Advance to round 2 and verify cache refreshes cleanly
    eng.start_next_round()
    assert eng.world.walls_dissolved is False
    assert obs_wall_tuples() == raw_wall_tuples()


def test_iter_bot_transitions_for_imitation_learning() -> None:
    enc = _MinimalTestEncoder()
    rew = _EventCountingReward()

    transitions_a = collect_bot_rollouts(
        bots=("baseline_master", "baseline_novice"),
        config=_small_ffa_overrides(duration=6.0),
        episodes=1,
        obs_encoder=enc,
        reward_fn=rew,
        action_adapter="discrete",
        frame_skip=2,
        max_steps=20,
        record_agents=("p0",),
        seed=31,
    )
    assert len(transitions_a) > 0
    assert enc.reset_calls == 1
    assert rew.reset_calls == 1
    disc = DiscreteActionAdapter()
    for tr in transitions_a:
        assert isinstance(tr, Transition)
        assert tr.agent_id == "p0"
        assert isinstance(tr.obs, np.ndarray) and tr.obs.shape == (8,)
        assert isinstance(tr.next_obs, np.ndarray) and tr.next_obs.shape == (8,)
        assert isinstance(tr.action, int) and 0 <= tr.action < 36
        assert disc.decode(tr.action) == tr.raw_action
        assert "raw_obs" not in tr.info

    # Determinism check with identical seed
    transitions_b = collect_bot_rollouts(
        bots=("baseline_master", "baseline_novice"),
        config=_small_ffa_overrides(duration=6.0),
        episodes=1,
        obs_encoder=_MinimalTestEncoder(),
        reward_fn=_EventCountingReward(),
        action_adapter="discrete",
        frame_skip=2,
        max_steps=20,
        record_agents=("p0",),
        seed=31,
    )
    assert [(t.step, t.action, t.reward) for t in transitions_a] == [
        (t.step, t.action, t.reward) for t in transitions_b
    ]

    # Raw observation mode + include_raw_obs_in_info=True
    raw_transitions = list(
        iter_bot_transitions(
            bots=("baseline_master", "noop"),
            config=_small_dm_overrides(duration=5.0),
            episodes=1,
            obs_encoder=None,
            action_adapter="multi_discrete",
            max_steps=10,
            include_raw_obs_in_info=True,
            seed=7,
        )
    )
    assert len(raw_transitions) > 0
    assert isinstance(raw_transitions[0].obs, Observation)
    assert isinstance(raw_transitions[0].info["raw_obs"], Observation)


def test_cli_init_rl_contestant_and_sync_lifecycle(tmp_path: Path) -> None:
    # Minimal fake repo root with pyproject.toml
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "tank-arena"\n', encoding="utf-8")

    # 1. Create one RL contestant and one standard contestant via CLI
    rc_rl = cli_main(
        ["init-contestant", "demo_rl_bot", "--type", "rl", "--repo-root", str(tmp_path)]
    )
    assert rc_rl == 0
    rc_std = cli_main(
        ["init-contestant", "demo_std_bot", "--repo-root", str(tmp_path)]
    )
    assert rc_std == 0

    rl_dir = tmp_path / "contestants" / "demo_rl_bot"
    std_dir = tmp_path / "contestants" / "demo_std_bot"

    for rel in (*RL_USER_STARTER_FILES, *RL_MANAGED_FILES):
        assert (rl_dir / rel).is_file(), f"Missing RL file: {rel}"
    assert not (std_dir / RL_GUIDE_FILENAME).exists()

    # 2. Auto-discovery & hot-loader work identically for RL contestant in both modes
    discovered_ids = {d["id"] for d in discover_bots(repo_root=tmp_path)}
    assert "demo_rl_bot" in discovered_ids
    assert "demo_std_bot" in discovered_ids

    cfg = MatchConfig(
        maze=MazeConfig(cols=6, rows=5),
        participants=[
            ParticipantConfig(id="p0", name="RL"),
            ParticipantConfig(id="p1", name="Opp"),
        ],
    )
    for mode_id in ("free_for_all", "deathmatch"):
        bot_inst = load_bot_instance("demo_rl_bot", mode_id=mode_id, repo_root=tmp_path)
        assert isinstance(bot_inst, RLBotAdapter)
        eng = SimulationEngine(cfg, seed=4)
        guard = BotGuard("p0", bot_inst, timeout_ms=15.0)
        try:
            guard.on_round_start(eng.get_map_info(), eng.config.model_dump(), round_index=1)
            for _ in range(10):
                act = guard.act(eng.get_observation("p0"))
                assert isinstance(act, Action)
                eng.step({"p0": act, "p1": Action()}, build_snapshot=False)
            stats = guard.stats_dict()
            assert stats["timeout_count"] == 0
            assert stats["error_count"] == 0
        finally:
            guard.close()

    # 3. Generated train.py runs cleanly in gym, parallel, and BC collection modes
    for extra_args in (
        ["--mode", "free_for_all", "--env", "gym", "--episodes", "1", "--max-steps", "10"],
        ["--mode", "deathmatch", "--env", "parallel", "--players", "2", "--episodes", "1", "--max-steps", "10"],
        ["--mode", "free_for_all", "--collect-bc-episodes", "1", "--max-steps", "10"],
    ):
        proc = subprocess.run(
            [sys.executable, str(rl_dir / "train.py"), *extra_args],
            cwd=str(rl_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"train.py failed ({extra_args}): {proc.stderr}\n{proc.stdout}"

    # 3b. Generated test_local.py runs cleanly against baseline under 15ms BotGuard
    local_proc = subprocess.run(
        [
            sys.executable,
            str(rl_dir / "test_local.py"),
            "--mode",
            "free_for_all",
            "--opponents",
            "baseline_novice",
            "--rounds",
            "1",
            "--duration",
            "5",
            "--map-size",
            "small",
            "--no-log",
        ],
        cwd=str(rl_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert local_proc.returncode == 0, (
        f"test_local.py failed: {local_proc.stderr}\n{local_proc.stdout}"
    )
    assert "timeouts=0 errors=0" in local_proc.stdout

    # 4. sync_contestants updates RL_GUIDE.md only for RL contestant and preserves user files
    custom_marker = "# USER CUSTOM CONTENT\n"
    (rl_dir / "train.py").write_text(custom_marker, encoding="utf-8")
    (rl_dir / "checkpoints" / "free_for_all_policy.npz").write_bytes(b"weights")

    sync_res = sync_contestants(repo_root=tmp_path)
    by_name = {item["name"]: item for item in sync_res}
    assert by_name["demo_rl_bot"]["contestant_type"] == "rl"
    assert set(by_name["demo_rl_bot"]["updated_files"]) == set(RL_MANAGED_FILES)
    assert by_name["demo_std_bot"]["contestant_type"] == "standard"
    assert set(by_name["demo_std_bot"]["updated_files"]) == set(MANAGED_FILES)
    assert not (std_dir / RL_GUIDE_FILENAME).exists()
    assert (rl_dir / "train.py").read_text(encoding="utf-8") == custom_marker
    assert (rl_dir / "checkpoints" / "free_for_all_policy.npz").read_bytes() == b"weights"

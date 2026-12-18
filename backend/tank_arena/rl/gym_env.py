from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

import gymnasium as gym
from gymnasium import spaces

from tank_arena.core.config import MatchConfig
from tank_arena.core.engine import SimulationEngine, player_events
from tank_arena.sdk.models import Action, Observation

from ._common import build_agent_info, build_rl_match_config, is_ffa_time_draw, render_world_ansi
from .actions import ActionAdapter, ActionAdapterName, resolve_action_adapter
from .interfaces import (
    ObservationEncoder,
    RawObservationSpace,
    RewardContext,
    RewardFn,
    reset_hook_if_present,
)
from .opponents import OpponentSlot, OpponentSpec


class TankArenaGymEnv(gym.Env[Any, Any]):
    """Single-agent Gymnasium Env wrapping Tank Arena's deterministic SimulationEngine.

    Controls one ego tank (`ego_agent_id`) against pluggable in-process opponents
    (built-in baselines, contestants, callables, or RLBotAdapter self-play snapshots).

    Strictly objective by default:
      - When `obs_encoder` is None, returns raw SDK `Observation` objects.
      - When `reward_fn` is None, returns neutral `0.0` per step.
      - Trainers supply custom `obs_encoder` and `reward_fn` freely.
    """

    metadata: dict[str, Any] = {
        "render_modes": ["ansi", "state_dict"],
        "render_fps": 60,
    }

    def __init__(
        self,
        config: MatchConfig | Mapping[str, Any] | None = None,
        *,
        mode_id: str | None = None,
        opponents: Sequence[OpponentSpec] = ("baseline_novice",),
        ego_agent_id: str | None = None,
        obs_encoder: ObservationEncoder | None = None,
        reward_fn: RewardFn | None = None,
        action_adapter: ActionAdapter | ActionAdapterName = "multi_discrete",
        frame_skip: int = 1,
        max_steps: int | None = None,
        single_round: bool = True,
        include_raw_obs_in_info: bool = False,
        render_mode: Literal["ansi", "state_dict"] | None = None,
        config_path: Path | str | None = None,
        repo_root: Path | None = None,
    ) -> None:
        super().__init__()
        if frame_skip < 1:
            raise ValueError(f"frame_skip must be >= 1, got {frame_skip}")
        if max_steps is not None and max_steps < 1:
            raise ValueError(f"max_steps must be >= 1 or None, got {max_steps}")
        if render_mode is not None and render_mode not in ("ansi", "state_dict"):
            raise ValueError(
                f"Unsupported render_mode: {render_mode!r}. Expected 'ansi', 'state_dict', or None."
            )

        opp_list = list(opponents)
        if not opp_list:
            raise ValueError("TankArenaGymEnv requires at least 1 opponent.")

        # Determine participant count from explicit config.participants or 1 + len(opponents)
        has_explicit_participants = (
            isinstance(config, MatchConfig) and bool(config.participants)
        ) or (
            isinstance(config, Mapping) and bool(config.get("participants"))
        )
        requested_num_agents = None if has_explicit_participants else (1 + len(opp_list))

        self._repo_root = repo_root
        self._match_config: MatchConfig = build_rl_match_config(
            config,
            mode_id=mode_id,
            num_agents=requested_num_agents,
            config_path=config_path,
            repo_root=repo_root,
        )

        participant_ids = [p.id for p in self._match_config.participants]
        if ego_agent_id is None:
            self.ego_agent_id: str = participant_ids[0]
        else:
            if ego_agent_id not in participant_ids:
                raise KeyError(
                    f"ego_agent_id {ego_agent_id!r} not found in participants {participant_ids}"
                )
            self.ego_agent_id = ego_agent_id

        self.opponent_ids: list[str] = [
            pid for pid in participant_ids if pid != self.ego_agent_id
        ]
        if len(opp_list) != len(self.opponent_ids):
            raise ValueError(
                f"Expected {len(self.opponent_ids)} opponents for participants {participant_ids}, "
                f"got {len(opp_list)}"
            )

        self.frame_skip: int = int(frame_skip)
        self.max_steps: int | None = max_steps
        self.single_round: bool = bool(single_round)
        self.include_raw_obs_in_info: bool = bool(include_raw_obs_in_info)
        self.render_mode: Literal["ansi", "state_dict"] | None = render_mode

        self._obs_encoder: ObservationEncoder | None = obs_encoder
        self._reward_fn: RewardFn | None = reward_fn
        self._action_adapter: ActionAdapter = resolve_action_adapter(action_adapter)

        self.observation_space: spaces.Space[Any] = (
            obs_encoder.observation_space if obs_encoder is not None else RawObservationSpace()
        )
        self.action_space: spaces.Space[Any] = self._action_adapter.action_space

        self._opponent_slots: dict[str, OpponentSlot] = {}
        self.set_opponents(opp_list)

        self._episode_seed: int = 0
        self._step_count: int = 0
        self._episode_done: bool = False
        self._engine: SimulationEngine = SimulationEngine(self._match_config, seed=0)
        self._last_raw_obs: Observation | None = None

    @property
    def engine(self) -> SimulationEngine:
        """Read-only access to the underlying SimulationEngine."""
        return self._engine

    @property
    def match_config(self) -> MatchConfig:
        return self._match_config

    def set_opponents(self, opponents: Sequence[OpponentSpec]) -> None:
        """Hot-swap opponent bots/policies (takes full effect on the next reset or immediately)."""
        opp_list = list(opponents)
        if len(opp_list) != len(self.opponent_ids):
            raise ValueError(
                f"Expected {len(self.opponent_ids)} opponents, got {len(opp_list)}"
            )
        mode_id = self._match_config.mode.mode_id
        self._opponent_slots = {
            oid: OpponentSlot(spec, mode_id=mode_id, repo_root=self._repo_root)
            for oid, spec in zip(self.opponent_ids, opp_list)
        }

    def _encode_obs(self, raw_obs: Observation) -> Any:
        return self._obs_encoder.encode(raw_obs) if self._obs_encoder is not None else raw_obs

    def _notify_round_hooks(self, map_info: dict[str, Any]) -> None:
        cfg_dict = self._engine.config.model_dump()
        reset_hook_if_present(self._obs_encoder, map_info, cfg_dict)
        if self._reward_fn is not self._obs_encoder:
            reset_hook_if_present(self._reward_fn, map_info, cfg_dict)
        for slot in self._opponent_slots.values():
            slot.on_round_start(map_info, cfg_dict)

    def _collect_opponent_actions(self) -> dict[str, Action]:
        actions: dict[str, Action] = {}
        for oid, slot in self._opponent_slots.items():
            if self._engine.world.tanks[oid].alive:
                opp_obs = self._engine.get_observation(oid)
                actions[oid] = slot.act(opp_obs)
            else:
                actions[oid] = Action()
        return actions

    def _fast_forward_bots_to_round_end(
        self,
        accumulated_events: list[dict[str, Any]],
        max_ff_ticks: int = 20000,
    ) -> tuple[Any, int]:
        """In multi-round FFA, fast-forward remaining alive bots after ego dies."""
        last_result = None
        extra_ticks = 0
        while not self._engine.world.round_over and extra_ticks < max_ff_ticks:
            actions = self._collect_opponent_actions()
            actions[self.ego_agent_id] = Action()
            last_result = self._engine.step(actions, build_snapshot=False)
            extra_ticks += 1
            if last_result.events:
                accumulated_events.extend(last_result.events)
        return last_result, extra_ticks

    def reset(
        self,
        *,
        seed: int | None = None,
        options: dict[str, Any] | None = None,
    ) -> tuple[Any, dict[str, Any]]:
        super().reset(seed=seed)

        if seed is not None:
            self._episode_seed = int(seed)
            self.action_space.seed(int(seed))
            try:
                self.observation_space.seed(int(seed))
            except Exception:
                pass
        else:
            self._episode_seed = int(self.np_random.integers(0, 2**31 - 1))

        for slot in self._opponent_slots.values():
            slot.reset_episode()

        map_info = self._engine.reset(seed=self._episode_seed)
        self._step_count = 0
        self._episode_done = False
        self._notify_round_hooks(map_info)

        raw_obs = self._engine.get_observation(self.ego_agent_id)
        self._last_raw_obs = raw_obs
        obs = self._encode_obs(raw_obs)
        info = build_agent_info(
            self._engine.world,
            self.ego_agent_id,
            raw_obs,
            events=[],
            include_raw_obs=self.include_raw_obs_in_info,
            include_standings=False,
            ticks_elapsed=0,
        )
        return obs, info

    def step(self, action: Any) -> tuple[Any, float, bool, bool, dict[str, Any]]:
        ego_action = self._action_adapter.decode(action)
        prev_raw_obs = self._last_raw_obs

        world = self._engine.world
        is_ffa = world.mode_id == "free_for_all"

        accumulated_events: list[dict[str, Any]] = []
        ticks_elapsed = 0
        last_result = None

        for _ in range(self.frame_skip):
            tick_actions = self._collect_opponent_actions()
            tick_actions[self.ego_agent_id] = ego_action
            last_result = self._engine.step(tick_actions, build_snapshot=False)
            ticks_elapsed += 1
            if last_result.events:
                accumulated_events.extend(last_result.events)
            if last_result.round_over:
                break
            if self.single_round and is_ffa and not world.tanks[self.ego_agent_id].alive:
                break

        assert last_result is not None
        self._step_count += 1
        hit_max_steps = self.max_steps is not None and self._step_count >= self.max_steps

        ego_alive = world.tanks[self.ego_agent_id].alive

        # If ego died mid-round in multi-round FFA, fast-forward remaining bots to finish the round
        if not self.single_round and is_ffa and not ego_alive and not last_result.round_over:
            ff_result, extra_ticks = self._fast_forward_bots_to_round_end(accumulated_events)
            if ff_result is not None:
                last_result = ff_result
                ticks_elapsed += extra_ticks

        round_over = last_result.round_over
        match_over = last_result.match_over
        ffa_time_draw = is_ffa_time_draw(world)

        episode_done_by_env = round_over if self.single_round else match_over
        should_advance_round = (
            not self.single_round and round_over and not match_over and not hit_max_steps
        )

        terminated = False
        truncated = False
        if episode_done_by_env:
            if ffa_time_draw and ego_alive:
                truncated = True
            else:
                terminated = True
        elif self.single_round and is_ffa and not ego_alive:
            terminated = True
        elif hit_max_steps:
            truncated = True

        step_raw_obs = self._engine.get_observation(self.ego_agent_id)

        visible_events = player_events(accumulated_events, self.ego_agent_id)
        if self._reward_fn is not None:
            ctx = RewardContext(
                agent_id=self.ego_agent_id,
                prev_obs=prev_raw_obs,
                action=ego_action,
                next_obs=step_raw_obs,
                events=tuple(visible_events),
                step_result=replace(last_result, events=player_events(last_result.events, self.ego_agent_id)),
                terminated=terminated,
                truncated=truncated,
                ticks_elapsed=ticks_elapsed,
                round_over=round_over,
                match_over=match_over,
                round_winner_id=last_result.round_winner_id,
            )
            reward = float(self._reward_fn(ctx))
        else:
            reward = 0.0

        info = build_agent_info(
            world,
            self.ego_agent_id,
            step_raw_obs,
            events=visible_events,
            step_result=last_result,
            include_raw_obs=self.include_raw_obs_in_info,
            include_standings=round_over or terminated or truncated,
            ticks_elapsed=ticks_elapsed,
        )

        if should_advance_round:
            map_info = self._engine.start_next_round()
            self._notify_round_hooks(map_info)
            next_raw_obs = self._engine.get_observation(self.ego_agent_id)
            self._last_raw_obs = next_raw_obs
            obs = self._encode_obs(next_raw_obs)
            if self.include_raw_obs_in_info:
                info["raw_obs"] = next_raw_obs
        else:
            self._last_raw_obs = step_raw_obs
            obs = self._encode_obs(step_raw_obs)

        self._episode_done = terminated or truncated
        return obs, reward, bool(terminated), bool(truncated), info

    def render(self) -> str | dict[str, Any] | None:
        if self.render_mode is None:
            return None
        if self.render_mode == "ansi":
            return render_world_ansi(self._engine.world)
        standings = self._engine.mode.compute_standings(
            self._engine.world, self._engine.config
        )
        return self._engine.build_state_snapshot(standings, [])

    def close(self) -> None:
        self._last_raw_obs = None

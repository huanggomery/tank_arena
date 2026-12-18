from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

from gymnasium import spaces
import numpy as np
from pettingzoo import ParallelEnv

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


class TankArenaParallelEnv(ParallelEnv[str, Any, Any]):
    """PettingZoo ParallelEnv wrapping Tank Arena's deterministic SimulationEngine.

    Strictly objective by default:
      - When `obs_encoder` is None, returns raw SDK `Observation` objects.
      - When `reward_fn` is None, returns neutral `0.0` per step (all objective events
        and metrics are exposed via `RewardContext` and `infos`).
      - Trainers supply their own `obs_encoder` and `reward_fn` (shared or per-agent)
        to customize feature representations and reward shaping freely.
    """

    metadata: dict[str, Any] = {
        "name": "tank_arena_v0",
        "is_parallelizable": True,
        "render_modes": ["ansi", "state_dict"],
    }

    def __init__(
        self,
        config: MatchConfig | Mapping[str, Any] | None = None,
        *,
        mode_id: str | None = None,
        num_agents: int | None = None,
        obs_encoder: ObservationEncoder | Mapping[str, ObservationEncoder] | None = None,
        reward_fn: RewardFn | Mapping[str, RewardFn] | None = None,
        action_adapter: (
            ActionAdapter
            | ActionAdapterName
            | Mapping[str, ActionAdapter | ActionAdapterName]
        ) = "multi_discrete",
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

        self._match_config: MatchConfig = build_rl_match_config(
            config,
            mode_id=mode_id,
            num_agents=num_agents,
            config_path=config_path,
            repo_root=repo_root,
        )
        self.possible_agents: list[str] = [p.id for p in self._match_config.participants]
        self.agents: list[str] = []

        self.frame_skip: int = int(frame_skip)
        self.max_steps: int | None = max_steps
        self.single_round: bool = bool(single_round)
        self.include_raw_obs_in_info: bool = bool(include_raw_obs_in_info)
        self.render_mode: Literal["ansi", "state_dict"] | None = render_mode

        # Resolve per-agent encoders, reward functions, and action adapters
        self._obs_encoders: dict[str, ObservationEncoder | None] = self._resolve_per_agent_optional(
            obs_encoder, "obs_encoder"
        )
        self._reward_fns: dict[str, RewardFn | None] = self._resolve_per_agent_optional(
            reward_fn, "reward_fn"
        )
        self._action_adapters: dict[str, ActionAdapter] = self._resolve_per_agent_action_adapters(
            action_adapter
        )

        # Cache per-agent spaces (required by PettingZoo ParallelEnv API contract)
        self._observation_spaces: dict[str, spaces.Space[Any]] = {}
        self._action_spaces: dict[str, spaces.Space[Any]] = {}
        for agent in self.possible_agents:
            enc = self._obs_encoders[agent]
            self._observation_spaces[agent] = (
                enc.observation_space if enc is not None else RawObservationSpace()
            )
            self._action_spaces[agent] = self._action_adapters[agent].action_space

        self._rng: np.random.Generator | None = None
        self._episode_seed: int = 0
        self._step_count: int = 0
        self._engine: SimulationEngine = SimulationEngine(self._match_config, seed=0)
        self._last_raw_obs: dict[str, Observation] = {}

    def _resolve_per_agent_optional(
        self,
        value: Any,
        param_name: str,
    ) -> dict[str, Any]:
        if isinstance(value, Mapping):
            unknown = set(value.keys()) - set(self.possible_agents)
            if unknown:
                raise KeyError(
                    f"Unknown agent IDs in {param_name}: {sorted(unknown)}. "
                    f"Valid agents: {self.possible_agents}"
                )
            return {agent: value.get(agent) for agent in self.possible_agents}
        return {agent: value for agent in self.possible_agents}

    def _resolve_per_agent_action_adapters(
        self,
        spec: (
            ActionAdapter
            | ActionAdapterName
            | Mapping[str, ActionAdapter | ActionAdapterName]
        ),
    ) -> dict[str, ActionAdapter]:
        if isinstance(spec, Mapping):
            unknown = set(spec.keys()) - set(self.possible_agents)
            if unknown:
                raise KeyError(
                    f"Unknown agent IDs in action_adapter: {sorted(unknown)}. "
                    f"Valid agents: {self.possible_agents}"
                )
            return {
                agent: resolve_action_adapter(spec.get(agent, "multi_discrete"))
                for agent in self.possible_agents
            }
        # Create independent adapter instances per agent so space RNG seeding stays isolated
        if isinstance(spec, ActionAdapter):
            return {agent: spec for agent in self.possible_agents}
        return {agent: resolve_action_adapter(spec) for agent in self.possible_agents}

    @property
    def engine(self) -> SimulationEngine:
        """Read-only access to the underlying SimulationEngine."""
        return self._engine

    @property
    def match_config(self) -> MatchConfig:
        return self._match_config

    def observation_space(self, agent: str) -> spaces.Space[Any]:
        return self._observation_spaces[agent]

    def action_space(self, agent: str) -> spaces.Space[Any]:
        return self._action_spaces[agent]

    def _notify_round_hooks(self, map_info: dict[str, Any]) -> None:
        cfg_dict = self._engine.config.model_dump()
        seen_ids: set[int] = set()
        for obj in (*self._obs_encoders.values(), *self._reward_fns.values()):
            if obj is None or id(obj) in seen_ids:
                continue
            seen_ids.add(id(obj))
            reset_hook_if_present(obj, map_info, cfg_dict)

    def _encode_obs(self, agent: str, raw_obs: Observation) -> Any:
        encoder = self._obs_encoders[agent]
        return encoder.encode(raw_obs) if encoder is not None else raw_obs

    def reset(
        self,
        seed: int | None = None,
        options: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
        if seed is not None:
            self._rng = np.random.default_rng(int(seed))
            self._episode_seed = int(seed)
            for idx, agent in enumerate(self.possible_agents):
                self._action_spaces[agent].seed(int(seed) + idx)
                try:
                    self._observation_spaces[agent].seed(int(seed) + idx)
                except Exception:
                    pass
        else:
            if self._rng is None:
                self._rng = np.random.default_rng()
            self._episode_seed = int(self._rng.integers(0, 2**31 - 1))

        map_info = self._engine.reset(seed=self._episode_seed)
        self._step_count = 0
        self.agents = list(self.possible_agents)
        self._notify_round_hooks(map_info)

        observations: dict[str, Any] = {}
        infos: dict[str, dict[str, Any]] = {}
        self._last_raw_obs = {}

        for agent in self.agents:
            raw_obs = self._engine.get_observation(agent)
            self._last_raw_obs[agent] = raw_obs
            observations[agent] = self._encode_obs(agent, raw_obs)
            infos[agent] = build_agent_info(
                self._engine.world,
                agent,
                raw_obs,
                events=[],
                include_raw_obs=self.include_raw_obs_in_info,
                include_standings=False,
                ticks_elapsed=0,
            )

        return observations, infos

    def step(
        self,
        actions: dict[str, Any],
    ) -> tuple[
        dict[str, Any],
        dict[str, float],
        dict[str, bool],
        dict[str, bool],
        dict[str, dict[str, Any]],
    ]:
        if not self.agents:
            return {}, {}, {}, {}, {}

        active_agents = list(self.agents)
        decoded_actions: dict[str, Action] = {}
        for agent in self.possible_agents:
            if agent in actions:
                decoded_actions[agent] = self._action_adapters[agent].decode(actions[agent])
            else:
                decoded_actions[agent] = Action()

        prev_raw_obs = dict(self._last_raw_obs)

        # Advance simulation by up to frame_skip ticks, stopping early on round_over
        accumulated_events: list[dict[str, Any]] = []
        ticks_elapsed = 0
        last_result = None
        for _ in range(self.frame_skip):
            last_result = self._engine.step(decoded_actions, build_snapshot=False)
            ticks_elapsed += 1
            if last_result.events:
                accumulated_events.extend(last_result.events)
            if last_result.round_over:
                break

        assert last_result is not None
        self._step_count += 1
        hit_max_steps = self.max_steps is not None and self._step_count >= self.max_steps

        world = self._engine.world
        is_ffa = world.mode_id == "free_for_all"
        round_over = last_result.round_over
        match_over = last_result.match_over
        ffa_time_draw = is_ffa_time_draw(world)

        # Determine whether the entire episode ends on this step
        episode_done_by_env = round_over if self.single_round else match_over
        # For multi-round episodes, advance to the next round after capturing round-end observations
        should_advance_round = (
            not self.single_round and round_over and not match_over and not hit_max_steps
        )

        # Capture end-of-step observations before any round transition so reward_fn sees terminal state
        step_raw_obs: dict[str, Observation] = {
            agent: self._engine.get_observation(agent) for agent in active_agents
        }

        observations: dict[str, Any] = {}
        rewards: dict[str, float] = {}
        terminations: dict[str, bool] = {}
        truncations: dict[str, bool] = {}
        infos: dict[str, dict[str, Any]] = {}

        for agent in active_agents:
            raw_obs = step_raw_obs[agent]
            tank_alive = world.tanks[agent].alive

            term = False
            trunc = False

            if episode_done_by_env:
                if ffa_time_draw and tank_alive:
                    trunc = True
                else:
                    term = True
            elif self.single_round and is_ffa and not tank_alive:
                # Permanently eliminated mid-round in single-round FFA
                term = True
            elif hit_max_steps:
                trunc = True

            visible_events = player_events(accumulated_events, agent)
            reward_fn = self._reward_fns[agent]
            if reward_fn is not None:
                ctx = RewardContext(
                    agent_id=agent,
                    prev_obs=prev_raw_obs.get(agent),
                    action=decoded_actions[agent],
                    next_obs=raw_obs,
                    events=tuple(visible_events),
                    step_result=replace(last_result, events=player_events(last_result.events, agent)),
                    terminated=term,
                    truncated=trunc,
                    ticks_elapsed=ticks_elapsed,
                    round_over=round_over,
                    match_over=match_over,
                    round_winner_id=last_result.round_winner_id,
                )
                rew = float(reward_fn(ctx))
            else:
                rew = 0.0

            rewards[agent] = rew
            terminations[agent] = bool(term)
            truncations[agent] = bool(trunc)
            infos[agent] = build_agent_info(
                world,
                agent,
                raw_obs,
                events=visible_events,
                step_result=last_result,
                include_raw_obs=self.include_raw_obs_in_info,
                include_standings=round_over or episode_done_by_env or hit_max_steps,
                ticks_elapsed=ticks_elapsed,
            )

        if should_advance_round:
            map_info = self._engine.start_next_round()
            self._notify_round_hooks(map_info)
            for agent in active_agents:
                next_round_obs = self._engine.get_observation(agent)
                self._last_raw_obs[agent] = next_round_obs
                observations[agent] = self._encode_obs(agent, next_round_obs)
                if self.include_raw_obs_in_info:
                    infos[agent]["raw_obs"] = next_round_obs
        else:
            for agent in active_agents:
                self._last_raw_obs[agent] = step_raw_obs[agent]
                observations[agent] = self._encode_obs(agent, step_raw_obs[agent])

        # Prune terminated/truncated agents per PettingZoo ParallelEnv spec
        self.agents = [
            agent
            for agent in active_agents
            if not (terminations[agent] or truncations[agent])
        ]

        return observations, rewards, terminations, truncations, infos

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
        self.agents = []
        self._last_raw_obs = {}

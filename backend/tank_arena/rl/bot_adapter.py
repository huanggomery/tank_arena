from __future__ import annotations

from collections.abc import Callable
from typing import Any

from tank_arena.sdk.base import BaseBot
from tank_arena.sdk.models import Action, Observation

from .actions import ActionAdapter, ActionAdapterName, resolve_action_adapter
from .interfaces import ObservationEncoder, reset_hook_if_present


class RLBotAdapter(BaseBot):
    """Bridges any trained RL policy into Tank Arena's BaseBot interface.

    Reuses the exact `obs_encoder`, `action_adapter`, and `frame_skip` from training
    so live matches, `arena-cli`, WebSocket sessions, and 60Hz replays suffer zero
    train/serve skew.

    Tip for 15ms BotGuard compliance:
      - Load model weights and pass `warmup_obs` inside `__init__()` (executed outside
        BotGuard's per-step timer) so PyTorch CPU/MPS or ONNX JIT compilation happens
        before tick 1.
    """

    def __init__(
        self,
        policy: Callable[[Any], Any],
        *,
        obs_encoder: ObservationEncoder | None = None,
        action_adapter: ActionAdapter | ActionAdapterName = "multi_discrete",
        frame_skip: int = 1,
        name: str = "RLBot",
        on_round_start_hook: Callable[[dict[str, Any], dict[str, Any]], None] | None = None,
        warmup_obs: Any | None = None,
    ) -> None:
        if frame_skip < 1:
            raise ValueError(f"frame_skip must be >= 1, got {frame_skip}")
        self.name = name
        self._policy = policy
        self._obs_encoder = obs_encoder
        self._action_adapter: ActionAdapter = resolve_action_adapter(action_adapter)
        self._frame_skip: int = int(frame_skip)
        self._on_round_start_hook = on_round_start_hook
        self._tick_counter: int = 0
        self._cached_action: Action = Action()

        if warmup_obs is not None:
            # Execute one silent dummy inference in __init__() outside BotGuard's 15ms window
            _ = self._policy(warmup_obs)
            self._reset_policy_state()

    def _reset_policy_state(self) -> None:
        reset_fn = getattr(self._policy, "reset", None)
        if callable(reset_fn):
            reset_fn()

    def on_round_start(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        self._tick_counter = 0
        self._cached_action = Action()
        reset_hook_if_present(self._obs_encoder, map_info, config)
        self._reset_policy_state()
        if self._on_round_start_hook is not None:
            self._on_round_start_hook(map_info, config)

    def act(self, obs: Observation) -> Action:
        if not obs.self_tank.alive:
            self._cached_action = Action()
            return self._cached_action

        if self._frame_skip > 1 and (self._tick_counter % self._frame_skip) != 0:
            self._tick_counter += 1
            return self._cached_action

        encoded_obs = self._obs_encoder.encode(obs) if self._obs_encoder is not None else obs
        raw_action = self._policy(encoded_obs)
        decoded = self._action_adapter.decode(raw_action)
        self._cached_action = decoded
        self._tick_counter += 1
        return decoded

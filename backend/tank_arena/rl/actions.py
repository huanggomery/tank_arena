from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import Any, Literal

from gymnasium import spaces
import numpy as np

from tank_arena.sdk.models import Action, Observation

ActionAdapterName = Literal["multi_discrete", "discrete", "raw"]
ActionAdapterSpec = "ActionAdapter | ActionAdapterName"


class RawActionSpace(spaces.Space[Action]):
    """Gymnasium Space representing native Tank Arena SDK Action objects."""

    def __init__(self) -> None:
        super().__init__(shape=None, dtype=None)

    def sample(self, mask: Any = None, probability: Any = None) -> Action:
        move = int(self.np_random.integers(-1, 2))
        turn = int(self.np_random.integers(-1, 2))
        fire = bool(self.np_random.integers(0, 2))
        use_item = bool(self.np_random.integers(0, 2))
        return Action(move=move, turn=turn, fire=fire, use_item=use_item)  # type: ignore[arg-type]

    def contains(self, x: Any) -> bool:
        return isinstance(x, Action)

    def __repr__(self) -> str:
        return "RawActionSpace(Action)"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, RawActionSpace)


class ActionAdapter(ABC):
    """Maps between an RL action space and Tank Arena's objective Action model."""

    @property
    @abstractmethod
    def action_space(self) -> spaces.Space[Any]:
        raise NotImplementedError

    @abstractmethod
    def decode(self, action: Any) -> Action:
        raise NotImplementedError

    @abstractmethod
    def encode(self, action: Action) -> Any:
        raise NotImplementedError


class MultiDiscreteActionAdapter(ActionAdapter):
    """Factored objective action space: MultiDiscrete([3, 3, 2, 2]).

    Components:
      - index 0: move in {0, 1, 2} -> {-1, 0, +1}
      - index 1: turn in {0, 1, 2} -> {-1, 0, +1}
      - index 2: fire in {0, 1}    -> {False, True}
      - index 3: use_item in {0, 1} -> {False, True}
    """

    def __init__(self) -> None:
        self._space = spaces.MultiDiscrete([3, 3, 2, 2])

    @property
    def action_space(self) -> spaces.MultiDiscrete:
        return self._space

    def decode(self, action: Any) -> Action:
        if isinstance(action, Action):
            return action
        if isinstance(action, Mapping):
            return Action(**action)
        arr = np.asarray(action, dtype=np.int64).reshape(-1)
        if arr.size != 4:
            raise ValueError(
                f"MultiDiscreteActionAdapter expected 4 elements [move, turn, fire, use_item], got {arr.size}"
            )
        move = max(-1, min(1, int(arr[0]) - 1))
        turn = max(-1, min(1, int(arr[1]) - 1))
        fire = bool(int(arr[2]))
        use_item = bool(int(arr[3]))
        return Action(move=move, turn=turn, fire=fire, use_item=use_item)  # type: ignore[arg-type]

    def encode(self, action: Action) -> np.ndarray:
        return np.array(
            [
                int(action.move) + 1,
                int(action.turn) + 1,
                1 if action.fire else 0,
                1 if action.use_item else 0,
            ],
            dtype=np.int64,
        )


class DiscreteActionAdapter(ActionAdapter):
    """Flattened objective action space: Discrete(36) covering all 3*3*2*2 combinations."""

    NUM_ACTIONS = 36

    def __init__(self) -> None:
        self._space = spaces.Discrete(self.NUM_ACTIONS)

    @property
    def action_space(self) -> spaces.Discrete:
        return self._space

    def decode(self, action: Any) -> Action:
        if isinstance(action, Action):
            return action
        if isinstance(action, Mapping):
            return Action(**action)
        idx = int(action)
        if not (0 <= idx < self.NUM_ACTIONS):
            raise ValueError(f"Discrete action index must be in [0, {self.NUM_ACTIONS - 1}], got {idx}")
        use_item = bool(idx % 2)
        idx //= 2
        fire = bool(idx % 2)
        idx //= 2
        turn = (idx % 3) - 1
        idx //= 3
        move = (idx % 3) - 1
        return Action(move=move, turn=turn, fire=fire, use_item=use_item)  # type: ignore[arg-type]

    def encode(self, action: Action) -> int:
        move_idx = int(action.move) + 1
        turn_idx = int(action.turn) + 1
        fire_idx = 1 if action.fire else 0
        item_idx = 1 if action.use_item else 0
        return ((move_idx * 3 + turn_idx) * 2 + fire_idx) * 2 + item_idx


class RawActionAdapter(ActionAdapter):
    """Pass-through adapter using native SDK Action objects (or dicts)."""

    def __init__(self) -> None:
        self._space = RawActionSpace()

    @property
    def action_space(self) -> RawActionSpace:
        return self._space

    def decode(self, action: Any) -> Action:
        if isinstance(action, Action):
            return action
        if isinstance(action, Mapping):
            return Action(**action)
        raise TypeError(f"RawActionAdapter expected Action or dict, got {type(action).__name__}")

    def encode(self, action: Action) -> Action:
        return action


def resolve_action_adapter(spec: ActionAdapter | ActionAdapterName) -> ActionAdapter:
    """Resolve a string preset or ActionAdapter instance into an ActionAdapter."""
    if isinstance(spec, ActionAdapter):
        return spec
    if spec == "multi_discrete":
        return MultiDiscreteActionAdapter()
    if spec == "discrete":
        return DiscreteActionAdapter()
    if spec == "raw":
        return RawActionAdapter()
    raise ValueError(
        f"Unknown action_adapter: {spec!r}. Expected 'multi_discrete', 'discrete', 'raw', or ActionAdapter."
    )


def compute_action_availability(obs: Observation) -> dict[str, bool]:
    """Objective per-tick availability flags derived directly from physics rules."""
    st = obs.self_tank
    is_charging = st.active_weapon is not None and st.active_weapon.charge_timer > 0.0
    can_move = st.alive and not is_charging
    can_fire = st.alive and not is_charging and st.ammo > 0 and st.fire_cooldown <= 0.0
    can_use_item = st.alive and not is_charging and st.held_item is not None
    return {
        "alive": st.alive,
        "is_charging": is_charging,
        "can_move": can_move,
        "can_fire": can_fire,
        "can_use_item": can_use_item,
    }

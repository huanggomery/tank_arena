from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from gymnasium import spaces

from tank_arena.core.types import StepResult
from tank_arena.sdk.models import Action, Observation


class RawObservationSpace(spaces.Space[Observation]):
    """Gymnasium Space representing unencoded Tank Arena SDK Observation objects."""

    def __init__(self) -> None:
        super().__init__(shape=None, dtype=None)

    def sample(self, mask: Any = None, probability: Any = None) -> Observation:
        raise NotImplementedError(
            "RawObservationSpace represents structured live Observation views and cannot be sampled."
        )

    def contains(self, x: Any) -> bool:
        return isinstance(x, Observation)

    def __repr__(self) -> str:
        return "RawObservationSpace(Observation)"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, RawObservationSpace)


@runtime_checkable
class ObservationEncoder(Protocol):
    """Protocol for user-defined observation encoders.

    Trainers implement this protocol (or subclass BaseObservationEncoder) to turn
    the objective SDK Observation into any tensor/dict/graph representation suited
    to their model architecture.
    """

    @property
    def observation_space(self) -> spaces.Space[Any]: ...

    def encode(self, obs: Observation) -> Any: ...


class BaseObservationEncoder(ABC):
    """Optional ABC base class for custom observation encoders."""

    @property
    @abstractmethod
    def observation_space(self) -> spaces.Space[Any]:
        raise NotImplementedError

    def reset(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        """Optional hook invoked when a new round starts (e.g. to cache static maze data)."""

    @abstractmethod
    def encode(self, obs: Observation) -> Any:
        raise NotImplementedError


class CallableObservationEncoder(BaseObservationEncoder):
    """Convenience wrapper turning a plain function + Space into an ObservationEncoder."""

    def __init__(
        self,
        encode_fn: Callable[[Observation], Any],
        observation_space: spaces.Space[Any],
        reset_fn: Callable[[dict[str, Any], dict[str, Any]], None] | None = None,
    ) -> None:
        self._encode_fn = encode_fn
        self._observation_space = observation_space
        self._reset_fn = reset_fn

    @property
    def observation_space(self) -> spaces.Space[Any]:
        return self._observation_space

    def reset(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        if self._reset_fn is not None:
            self._reset_fn(map_info, config)

    def encode(self, obs: Observation) -> Any:
        return self._encode_fn(obs)


@dataclass(frozen=True)
class RewardContext:
    """Objective per-step transition context passed to user-defined reward functions."""

    agent_id: str
    prev_obs: Observation | None
    action: Action
    next_obs: Observation
    events: tuple[dict[str, Any], ...]
    step_result: StepResult
    terminated: bool
    truncated: bool
    ticks_elapsed: int
    round_over: bool
    match_over: bool
    round_winner_id: str | None


RewardFn = Callable[[RewardContext], float]


class BaseRewardCalculator(ABC):
    """Optional stateful base class for user-defined reward functions."""

    def reset(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        """Optional hook invoked when a new round starts."""

    @abstractmethod
    def __call__(self, ctx: RewardContext) -> float:
        raise NotImplementedError


def reset_hook_if_present(obj: Any, map_info: dict[str, Any], config: dict[str, Any]) -> None:
    """Invoke obj.reset(map_info, config) when the custom hook defines it."""
    if obj is None:
        return
    reset_fn = getattr(obj, "reset", None)
    if callable(reset_fn):
        reset_fn(map_info, config)

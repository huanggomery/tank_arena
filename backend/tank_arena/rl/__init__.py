from __future__ import annotations

from .actions import (
    ActionAdapter,
    ActionAdapterName,
    DiscreteActionAdapter,
    MultiDiscreteActionAdapter,
    RawActionAdapter,
    RawActionSpace,
    compute_action_availability,
    resolve_action_adapter,
)
from .bot_adapter import RLBotAdapter
from .gym_env import TankArenaGymEnv
from .interfaces import (
    BaseObservationEncoder,
    BaseRewardCalculator,
    CallableObservationEncoder,
    ObservationEncoder,
    RawObservationSpace,
    RewardContext,
    RewardFn,
)
from .opponents import (
    CallableOpponentBot,
    NoopBot,
    OpponentSlot,
    OpponentSpec,
    resolve_opponent,
)
from .parallel_env import TankArenaParallelEnv
from .rollouts import Transition, collect_bot_rollouts, iter_bot_transitions

__all__ = [
    "ActionAdapter",
    "ActionAdapterName",
    "BaseObservationEncoder",
    "BaseRewardCalculator",
    "CallableObservationEncoder",
    "CallableOpponentBot",
    "DiscreteActionAdapter",
    "MultiDiscreteActionAdapter",
    "NoopBot",
    "ObservationEncoder",
    "OpponentSlot",
    "OpponentSpec",
    "RLBotAdapter",
    "RawActionAdapter",
    "RawActionSpace",
    "RawObservationSpace",
    "RewardContext",
    "RewardFn",
    "TankArenaGymEnv",
    "TankArenaParallelEnv",
    "Transition",
    "collect_bot_rollouts",
    "compute_action_availability",
    "iter_bot_transitions",
    "resolve_action_adapter",
    "resolve_opponent",
]

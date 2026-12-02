from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

from tank_arena.core.types import ScoreboardColumn
from tank_arena.sdk.models import Observation

if TYPE_CHECKING:
    from tank_arena.core.config import MatchConfig
    from tank_arena.core.engine import SimulationEngine
    from tank_arena.core.maze import MazeData
    from tank_arena.core.types import TankState, WorldState


class BaseGameMode(ABC):
    mode_id: str = ""
    display_name: str = ""
    description: str = ""

    @abstractmethod
    def scoreboard_schema(self) -> list[ScoreboardColumn]:
        raise NotImplementedError

    def on_match_start(self, world: WorldState, config: MatchConfig) -> None:
        return None

    def on_round_start(
        self,
        world: WorldState,
        config: MatchConfig,
        maze: MazeData,
    ) -> None:
        return None

    def on_tank_damaged(
        self,
        world: WorldState,
        config: MatchConfig,
        victim: TankState,
        attacker_id: str | None,
        source: str,
    ) -> None:
        return None

    def on_tank_killed(
        self,
        world: WorldState,
        config: MatchConfig,
        victim: TankState,
        killer_id: str | None,
        cause: str,
    ) -> None:
        return None

    def on_tick(
        self,
        world: WorldState,
        config: MatchConfig,
        maze: MazeData,
        dt: float,
        engine: SimulationEngine,
    ) -> None:
        return None

    def filter_observation(
        self,
        world: WorldState,
        agent_id: str,
        raw_obs: Observation,
    ) -> Observation:
        """Phase 3 Fog-of-War hook; default pass-through."""
        return raw_obs

    @abstractmethod
    def check_round_end(
        self,
        world: WorldState,
        config: MatchConfig,
    ) -> tuple[bool, str | None]:
        raise NotImplementedError

    def on_round_end(
        self,
        world: WorldState,
        config: MatchConfig,
        winner_id: str | None,
    ) -> None:
        return None

    @abstractmethod
    def compute_standings(
        self,
        world: WorldState,
        config: MatchConfig,
    ) -> list[dict[str, Any]]:
        raise NotImplementedError


class ModeRegistry:
    _modes: dict[str, type[BaseGameMode]] = {}

    @classmethod
    def register(cls, mode_cls: type[BaseGameMode]) -> type[BaseGameMode]:
        if not mode_cls.mode_id:
            raise ValueError("GameMode mode_id must be non-empty")
        cls._modes[mode_cls.mode_id] = mode_cls
        return mode_cls

    @classmethod
    def create(cls, mode_id: str) -> BaseGameMode:
        mode_cls = cls._modes.get(mode_id)
        if mode_cls is None:
            raise KeyError(f"Unknown game mode: {mode_id!r}")
        return mode_cls()

    @classmethod
    def list_meta(cls) -> list[dict[str, Any]]:
        return [
            {
                "id": m.mode_id,
                "name": m.display_name,
                "description": m.description,
            }
            for m in cls._modes.values()
        ]

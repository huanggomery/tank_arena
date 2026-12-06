from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from tank_arena.core.config import PowerUpConfig
    from tank_arena.core.engine import SimulationEngine
    from tank_arena.core.types import TankState, WorldState


class BasePowerUp(ABC):
    item_id: str = ""
    slot: Literal["weapon", "buff", "instant"] = "buff"
    display_name: str = ""

    def is_enabled(self, cfg: PowerUpConfig) -> bool:
        return True

    def defaults(self, cfg: PowerUpConfig) -> dict[str, Any]:
        return {}

    def on_pickup(
        self,
        world: WorldState,
        tank: TankState,
        cfg: PowerUpConfig,
        engine: SimulationEngine,
    ) -> None:
        """Optional hook called when picked up into the tank's inventory slot."""
        return None

    @abstractmethod
    def on_activate(
        self,
        world: WorldState,
        tank: TankState,
        cfg: PowerUpConfig,
        engine: SimulationEngine,
    ) -> None:
        """Activate this power-up when the tank consumes it from its inventory slot."""
        raise NotImplementedError

    def on_tick(
        self,
        world: WorldState,
        tank: TankState,
        dt: float,
        cfg: PowerUpConfig,
        engine: SimulationEngine,
    ) -> None:
        return None

    def on_fire(
        self,
        world: WorldState,
        tank: TankState,
        cfg: PowerUpConfig,
        engine: SimulationEngine,
    ) -> bool:
        """Return True if this power-up handled the fire action."""
        return False

    def on_before_damage(
        self,
        world: WorldState,
        tank: TankState,
        source: str,
        attacker_id: str | None,
        engine: SimulationEngine,
    ) -> bool:
        """Return False to cancel/absorb incoming damage."""
        return True

    def on_expire(
        self,
        world: WorldState,
        tank: TankState,
        engine: SimulationEngine,
    ) -> None:
        return None


class PowerUpRegistry:
    _items: dict[str, BasePowerUp] = {}

    @classmethod
    def register(cls, powerup: BasePowerUp) -> BasePowerUp:
        if not powerup.item_id:
            raise ValueError("PowerUp item_id must be non-empty")
        cls._items[powerup.item_id] = powerup
        return powerup

    @classmethod
    def get(cls, item_id: str) -> BasePowerUp | None:
        return cls._items.get(item_id)

    @classmethod
    def all(cls) -> list[BasePowerUp]:
        return list(cls._items.values())

    @classmethod
    def enabled_items(cls, cfg: PowerUpConfig) -> list[BasePowerUp]:
        if not cfg.enabled:
            return []
        return [p for p in cls._items.values() if p.is_enabled(cfg)]

    @classmethod
    def list_meta(cls, cfg: PowerUpConfig) -> list[dict[str, Any]]:
        return [
            {
                "id": p.item_id,
                "name": p.display_name,
                "display_name": p.display_name,
                "slot": p.slot,
                "defaults": p.defaults(cfg),
            }
            for p in cls._items.values()
        ]

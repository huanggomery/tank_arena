from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from .models import Action, Observation


class BaseBot(ABC):
    name: str = "UnnamedBot"

    def on_round_start(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        """Optional hook invoked before each round starts."""
        pass

    @abstractmethod
    def act(self, obs: Observation) -> Action:
        """Return an Action given the current read-only Observation."""
        raise NotImplementedError

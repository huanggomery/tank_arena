from __future__ import annotations

import random
from typing import Any

from tank_arena.sdk import Action, BaseBot, Observation


class RandomBot(BaseBot):
    name = "baseline_random"

    def __init__(self, seed: int = 42) -> None:
        self._rng = random.Random(seed)
        self._hold_ticks = 0
        self._move: int = 1
        self._turn: int = 0

    def on_round_start(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        self._hold_ticks = 0

    def act(self, obs: Observation) -> Action:
        if self._hold_ticks <= 0:
            self._hold_ticks = self._rng.randint(10, 35)
            self._move = self._rng.choice([-1, 0, 1, 1, 1])
            self._turn = self._rng.choice([-1, 0, 1])
        self._hold_ticks -= 1
        fire = self._rng.random() < 0.08
        return Action(move=self._move, turn=self._turn, fire=fire)  # type: ignore[arg-type]

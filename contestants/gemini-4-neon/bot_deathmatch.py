from __future__ import annotations

import math
from typing import Any

from game_params import DEFAULT_PARAMS, GameParams
from shared import wrap_angle
from tank_arena_sdk import Action, BaseBot, Observation


class Gemini4NeonDeathmatchBot(BaseBot):
    """Deathmatch (个人竞技) bot for contestant 'gemini-4-neon'."""

    name = "gemini-4-neon"

    def __init__(self) -> None:
        self.params: GameParams = DEFAULT_PARAMS

    def on_round_start(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        self.params = GameParams.from_round_config(config)

    def act(self, obs: Observation) -> Action:
        me = obs.self_tank
        if not me.alive:
            return Action()

        enemies = [
            t for t in obs.tanks
            if t.alive and not t.invuln and (t.team_id is None or t.team_id != me.team_id)
        ]
        if not enemies:
            return Action()

        target = min(enemies, key=lambda t: math.hypot(t.x - me.x, t.y - me.y))
        diff = wrap_angle(math.atan2(target.y - me.y, target.x - me.x) - me.angle)
        turn = 1 if diff > 0.08 else (-1 if diff < -0.08 else 0)
        can_fire = me.ammo > 0 or (me.active_weapon is not None and me.active_weapon.id == "laser")
        fire = abs(diff) < 0.2 and can_fire and me.fire_cooldown <= 0.0
        move = 1 if abs(diff) < 1.1 else 0
        return Action(move=move, turn=turn, fire=fire)  # type: ignore[arg-type]

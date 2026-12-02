from __future__ import annotations

import math
from typing import Any

from tank_arena.core.geometry import segment_intersection
from tank_arena.sdk import Action, BaseBot, Observation


def _wrap_angle(a: float) -> float:
    return (a + math.pi) % math.tau - math.pi


def _has_line_of_sight(
    x1: float, y1: float, x2: float, y2: float, obs: Observation
) -> bool:
    dx = x2 - x1
    dy = y2 - y1
    for w in obs.walls:
        hit = segment_intersection(x1, y1, dx, dy, w.x1, w.y1, w.x2, w.y2)
        if hit is not None and 1e-4 < hit[0] < 1.0 - 1e-4:
            return False
    return True


class GreedyBot(BaseBot):
    name = "baseline_greedy"

    def on_round_start(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        pass

    def act(self, obs: Observation) -> Action:
        me = obs.self_tank
        if not me.alive:
            return Action()

        cs = obs.map_info.cell_size
        my_cell = (
            max(0, min(obs.map_info.cols - 1, int(me.x // cs))),
            max(0, min(obs.map_info.rows - 1, int(me.y // cs))),
        )
        danger_cells = set(obs.hazard_cells) | set(obs.warning_cells)

        # If in hazard/warning cell, head toward safe center
        if my_cell in danger_cells:
            tx = (obs.safe_center[0] + 0.5) * cs
            ty = (obs.safe_center[1] + 0.5) * cs
            diff = _wrap_angle(math.atan2(ty - me.y, tx - me.x) - me.angle)
            turn = 1 if diff > 0.1 else (-1 if diff < -0.1 else 0)
            move = 1 if abs(diff) < 1.2 else 0
            return Action(move=move, turn=turn, fire=False)  # type: ignore[arg-type]

        enemies = [
            t for t in obs.tanks
            if t.alive and (t.team_id is None or t.team_id != me.team_id)
        ]
        if not enemies:
            return Action(move=0, turn=0, fire=False)

        nearest = min(enemies, key=lambda t: math.hypot(t.x - me.x, t.y - me.y))
        desired = math.atan2(nearest.y - me.y, nearest.x - me.x)
        diff = _wrap_angle(desired - me.angle)
        turn = 1 if diff > 0.08 else (-1 if diff < -0.08 else 0)
        los = _has_line_of_sight(me.x, me.y, nearest.x, nearest.y, obs)
        fire = los and abs(diff) < 0.18 and (me.ammo > 0 or me.active_weapon is not None)
        dist = math.hypot(nearest.x - me.x, nearest.y - me.y)
        move = 1 if (not los or dist > cs * 1.4) and abs(diff) < 1.3 else 0
        return Action(move=move, turn=turn, fire=fire)  # type: ignore[arg-type]

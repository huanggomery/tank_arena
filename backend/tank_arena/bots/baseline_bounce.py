from __future__ import annotations

import math
from typing import Any

from tank_arena.core.geometry import CircleTarget, trace_laser_beam
from tank_arena.core.types import WallSegment
from tank_arena.sdk import Action, BaseBot, Observation


def _wrap_angle(a: float) -> float:
    return (a + math.pi) % math.tau - math.pi


class BounceBot(BaseBot):
    name = "baseline_bounce"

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

        # 1. Evade incoming bullets
        for b in obs.bullets:
            dist = math.hypot(b.x - me.x, b.y - me.y)
            if dist < cs * 0.9:
                # Check if bullet is approaching us
                dot = (me.x - b.x) * b.vx + (me.y - b.y) * b.vy
                if dot > 0:
                    perp = math.atan2(b.vx, -b.vy)
                    diff = _wrap_angle(perp - me.angle)
                    turn = 1 if diff > 0.1 else (-1 if diff < -0.1 else 0)
                    return Action(move=1, turn=turn, fire=False)  # type: ignore[arg-type]

        # 2. Escape poison/warning cells
        if my_cell in danger_cells:
            tx = (obs.safe_center[0] + 0.5) * cs
            ty = (obs.safe_center[1] + 0.5) * cs
            diff = _wrap_angle(math.atan2(ty - me.y, tx - me.x) - me.angle)
            turn = 1 if diff > 0.1 else (-1 if diff < -0.1 else 0)
            return Action(move=1 if abs(diff) < 1.2 else 0, turn=turn, fire=False)  # type: ignore[arg-type]

        enemies = [
            t for t in obs.tanks
            if t.alive and (t.team_id is None or t.team_id != me.team_id)
        ]
        if not enemies:
            return Action()

        # 3. Check if current aim (direct or up to 2 bounces) hits an enemy without self-hit
        walls = [WallSegment(w.x1, w.y1, w.x2, w.y2) for w in obs.walls]
        targets = [CircleTarget(t.id, t.x, t.y, 16.0) for t in enemies]
        targets.append(CircleTarget(me.id, me.x, me.y, 15.0))

        can_fire = me.ammo > 0 or (me.active_weapon is not None and me.active_weapon.id == "laser")
        if can_fire and me.fire_cooldown <= 0.0:
            trace = trace_laser_beam(
                origin_x=me.x,
                origin_y=me.y,
                angle=me.angle,
                walls=walls,
                targets=targets,
                max_length=cs * 8.0,
                max_bounces=2,
            )
            if trace.hits:
                first_hit = trace.hits[0]
                if first_hit.target_id != me.id:
                    return Action(move=0, turn=0, fire=True)

        # 4. Grab nearby power-up if closer than nearest enemy
        nearest_enemy = min(enemies, key=lambda t: math.hypot(t.x - me.x, t.y - me.y))
        enemy_dist = math.hypot(nearest_enemy.x - me.x, nearest_enemy.y - me.y)
        goal_x, goal_y = nearest_enemy.x, nearest_enemy.y
        if obs.powerups:
            nearest_pu = min(obs.powerups, key=lambda p: math.hypot(p.x - me.x, p.y - me.y))
            if math.hypot(nearest_pu.x - me.x, nearest_pu.y - me.y) < min(enemy_dist, cs * 2.5):
                goal_x, goal_y = nearest_pu.x, nearest_pu.y

        # 5. Steer toward goal
        desired = math.atan2(goal_y - me.y, goal_x - me.x)
        diff = _wrap_angle(desired - me.angle)
        turn = 1 if diff > 0.08 else (-1 if diff < -0.08 else 0)
        move = 1 if abs(diff) < 1.1 else 0
        return Action(move=move, turn=turn, fire=False)  # type: ignore[arg-type]

from __future__ import annotations

import math
import random
from typing import Any

from tank_arena.sdk import Action, BaseBot, Observation
from tank_arena.sdk.physics import trace_muzzle_spawn

from ._combat import (
    can_fire_now,
    get_enemies,
    has_laser_ready,
    is_charging_laser,
    should_activate_held_item,
)
from ._nav import MazeNav, steer_to_point
from ._params import BotParams, wrap_angle


class NoviceBot(BaseBot):
    """Low-tier baseline ('新手'): basic maze pathfinding, hazard escape, and direct LOS firing."""

    name = "新手"

    def __init__(self, seed: int = 101) -> None:
        self.params: BotParams = BotParams()
        self.nav: MazeNav = MazeNav()
        self._rng = random.Random(seed)
        self._aim_jitter: float = 0.0
        self._next_shot_tick: int = 0

    def on_round_start(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        self.params = BotParams.from_round_config(config)
        self.nav.reset()
        self._aim_jitter = 0.0
        self._next_shot_tick = 0

    def act(self, obs: Observation) -> Action:
        me = obs.self_tank
        if not me.alive:
            return Action()
        if is_charging_laser(obs):
            # 新手沿原方向行驶，近距离接敌时刹车，保留基础难度。
            near = any(math.hypot(e.x - me.x, e.y - me.y) < 150 for e in get_enemies(obs))
            return Action(move=0 if near else 1)

        self.nav.sync(obs)
        cs = self.nav.cell_size
        tick = obs.match.tick
        if tick % 20 == 0:
            self._aim_jitter = self._rng.uniform(-0.11, 0.11)

        hazard = set(obs.hazard_cells)
        warning = set(obs.warning_cells)
        my_cell = self.nav.cell_of(me.x, me.y)

        # 1. Escape hazard or warning cells using BFS
        if my_cell in hazard or my_cell in warning:
            safe_cell = self.nav.find_nearest_safe_cell(my_cell, hazard, warning, obs.safe_center)
            gx, gy = self.nav.center_of(safe_cell)
            wx, wy = self.nav.next_waypoint(
                me.x,
                me.y,
                gx,
                gy,
                clearance=self.params.tank_radius,
                smooth=False,
                hazard_cells=hazard,
                warning_cells=warning,
            )
            move, turn = steer_to_point(me.x, me.y, me.angle, wx, wy, allow_reverse=False)
            return Action(move=move, turn=turn, fire=False)  # type: ignore[arg-type]

        # 2. Very basic reflex dodge for immediately approaching close bullets
        for b in obs.bullets:
            if b.owner_id == me.id and not self.params.self_damage_enabled:
                continue
            dist = math.hypot(b.x - me.x, b.y - me.y)
            if dist < cs * 0.65:
                dot = (me.x - b.x) * b.vx + (me.y - b.y) * b.vy
                if dot > 0.0 and self.nav.has_los(me.x, me.y, b.x, b.y):
                    perp = math.atan2(b.vx, -b.vy)
                    diff = wrap_angle(perp - me.angle)
                    turn = 1 if diff > 0.12 else (-1 if diff < -0.12 else 0)
                    use_item = me.held_item is not None and me.held_item.id == "shield"
                    return Action(move=1, turn=turn, fire=False, use_item=use_item)  # type: ignore[arg-type]

        enemies = get_enemies(obs)
        if not enemies:
            return Action()

        non_invuln = [e for e in enemies if not e.invuln]
        pool = non_invuln if non_invuln else enemies
        target = min(pool, key=lambda t: math.hypot(t.x - me.x, t.y - me.y))
        enemy_dist = math.hypot(target.x - me.x, target.y - me.y)

        use_item = should_activate_held_item(obs, self.nav, self.params, enemies)

        # 直射时加入小幅瞄准误差，激光按目标当前速度提前瞄准。
        los = self.nav.has_los(me.x, me.y, target.x, target.y)
        if los and not target.invuln and enemy_dist < cs * 5.0:
            lead = target.speed * self.params.laser_charge_duration if has_laser_ready(obs) else 0
            dx = target.x - me.x + lead * math.cos(target.angle)
            dy = target.y - me.y + lead * math.sin(target.angle)
            desired = math.atan2(dy, dx) + self._aim_jitter
            diff = wrap_angle(desired - me.angle)
            turn = 1 if diff > 0.10 else (-1 if diff < -0.10 else 0)

            fire = False
            if abs(diff) < 0.18 and tick >= self._next_shot_tick:
                if has_laser_ready(obs):
                    turn = 0
                    use_item = True
                    self._next_shot_tick = tick + self._rng.randint(24, 42)
                elif can_fire_now(obs):
                    spawn = trace_muzzle_spawn(
                        me.x,
                        me.y,
                        me.angle,
                        self.params.barrel_length,
                        self.params.bullet_speed,
                        self.params.bullet_max_bounces,
                        self.nav.compiled_walls,
                        targets=(),
                        bullet_radius=self.params.bullet_radius,
                    )
                    # Avoid point-blank wall self-explosion
                    if not spawn.destroyed and (not self.params.self_damage_enabled or spawn.bounce_count == 0):
                        fire = True
                        self._next_shot_tick = tick + self._rng.randint(24, 42)

            move = 1 if (enemy_dist > cs * 1.6 and abs(diff) < 0.85) else 0
            return Action(move=move, turn=turn, fire=fire, use_item=use_item)  # type: ignore[arg-type]

        # 4. Grab very nearby power-up if closer than enemy
        goal_x, goal_y = target.x, target.y
        if obs.powerups:
            nearest_pu = min(obs.powerups, key=lambda p: math.hypot(p.x - me.x, p.y - me.y))
            pu_dist = math.hypot(nearest_pu.x - me.x, nearest_pu.y - me.y)
            pu_cell = self.nav.cell_of(nearest_pu.x, nearest_pu.y)
            if pu_dist < min(enemy_dist, cs * 2.0) and pu_cell not in hazard and pu_cell not in warning:
                goal_x, goal_y = nearest_pu.x, nearest_pu.y

        # 5. Navigate via grid BFS (no corner smoothing)
        wx, wy = self.nav.next_waypoint(
            me.x,
            me.y,
            goal_x,
            goal_y,
            clearance=self.params.tank_radius,
            smooth=False,
            hazard_cells=hazard,
            warning_cells=warning,
        )
        move, turn = steer_to_point(me.x, me.y, me.angle, wx, wy, allow_reverse=False)
        return Action(move=move, turn=turn, fire=False, use_item=use_item)  # type: ignore[arg-type]

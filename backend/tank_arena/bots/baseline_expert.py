from __future__ import annotations

import math
import time
from typing import Any

from tank_arena.sdk import Action, BaseBot, Observation

from ._combat import (
    EnemyTracker,
    can_fire_now,
    check_current_aim_bullet_hit,
    effective_hp,
    get_enemies,
    has_laser_ready,
    has_shotgun,
    is_charging_laser,
    should_activate_held_item,
    solve_best_bullet_shot,
    solve_best_laser_shot,
)
from ._evade import ThreatPredictor, evaluate_evasion_actions
from ._nav import MazeNav, steer_to_point
from ._params import BotParams, wrap_angle


class ExpertBot(BaseBot):
    """Mid-tier baseline ('专家'): smooth pathing, lead aiming, basic 1-bounce, short-horizon dodge."""

    name = "专家"

    def __init__(self) -> None:
        self.params: BotParams = BotParams()
        self.nav: MazeNav = MazeNav()
        self.tracker: EnemyTracker = EnemyTracker()
        self.predictor: ThreatPredictor = ThreatPredictor()

    def on_round_start(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        self.params = BotParams.from_round_config(config)
        self.nav.reset()
        self.tracker.reset()
        self.predictor.reset()

    def act(self, obs: Observation) -> Action:
        me = obs.self_tank
        if not me.alive or is_charging_laser(obs):
            return Action()

        deadline = time.perf_counter() + 0.0045
        self.nav.sync(obs)
        self.tracker.update(obs, self.params)

        cs = self.nav.cell_size
        hazard = set(obs.hazard_cells)
        warning = set(obs.warning_cells)
        danger = hazard | warning
        my_cell = self.nav.cell_of(me.x, me.y)
        in_danger = my_cell in danger

        # 1. Short-horizon threat prediction
        threat = self.predictor.build_threat_field(
            obs,
            self.nav,
            self.params,
            horizon=0.85,
            max_bullet_dist=cs * 3.8,
        )

        enemies = get_enemies(obs)
        non_invuln = [e for e in enemies if not e.invuln]
        combat_targets = non_invuln if non_invuln else enemies
        self_safety_h = 0.65 if self.params.self_damage_enabled else 0.0

        # 2. Combat solution (direct lead + basic 1-bounce)
        shot = None
        want_fire = False
        laser_ready = has_laser_ready(obs)

        if non_invuln and (can_fire_now(obs) or laser_ready):
            if laser_ready:
                local_w = self.nav.local_walls(me.x, me.y, cs * 1.5)
                safe_to_charge = (not in_danger) and self.predictor.is_stationary_safe(
                    me.x,
                    me.y,
                    self.params.laser_charge_duration + 0.03,
                    threat,
                    local_w,
                    self.params,
                    margin=5.0,
                )
                shot = solve_best_laser_shot(
                    obs, self.nav, self.params, non_invuln, allow_bounces=False, deadline=deadline
                )
                if shot is not None and safe_to_charge and abs(wrap_angle(shot.angle - me.angle)) < 0.075:
                    return Action(move=0, turn=0, fire=False, use_item=True)
            elif can_fire_now(obs):
                snap = check_current_aim_bullet_hit(
                    obs,
                    self.nav,
                    self.params,
                    non_invuln,
                    max_bounces=0,
                    max_flight_time=1.05,
                    self_safety_horizon=self_safety_h,
                )
                if snap is not None:
                    want_fire = True
                    shot = snap
                else:
                    shot = solve_best_bullet_shot(
                        obs,
                        self.nav,
                        self.params,
                        self.tracker,
                        non_invuln,
                        allow_1_bounce=True,
                        allow_2_bounce=False,
                        lead_scale=0.65,
                        bounce_lead_scale=0.0,
                        self_safety_horizon=self_safety_h,
                        deadline=deadline,
                    )
                    if shot is not None and abs(wrap_angle(shot.angle - me.angle)) < 0.095:
                        want_fire = True

        want_use_item = should_activate_held_item(
            obs,
            self.nav,
            self.params,
            enemies,
            under_threat=(threat.immediate_danger or bool(threat.laser_threats)),
            has_shot_opportunity=want_fire,
        )

        # 3. Navigation goal
        if in_danger:
            safe_cell = self.nav.find_nearest_safe_cell(my_cell, hazard, warning, obs.safe_center)
            gx, gy = self.nav.center_of(safe_cell)
        elif not combat_targets:
            gx, gy = self.nav.center_of(obs.safe_center)
        else:
            primary = min(
                combat_targets,
                key=lambda e: math.hypot(e.x - me.x, e.y - me.y) + effective_hp(e) * 30.0,
            )
            gx, gy = primary.x, primary.y
            primary_dist = math.hypot(gx - me.x, gy - me.y)

            if obs.powerups:
                best_pu = None
                best_pu_dist = 1e9
                for pu in obs.powerups:
                    if self.nav.cell_of(pu.x, pu.y) in danger:
                        continue
                    d = math.hypot(pu.x - me.x, pu.y - me.y)
                    if d < best_pu_dist:
                        best_pu_dist = d
                        best_pu = pu
                if best_pu is not None and best_pu_dist < min(primary_dist * 0.9, cs * 2.8):
                    gx, gy = best_pu.x, best_pu.y

        wx, wy = self.nav.next_waypoint(
            me.x,
            me.y,
            gx,
            gy,
            clearance=self.params.tank_radius * 0.95,
            smooth=True,
            hazard_cells=hazard,
            warning_cells=warning,
        )

        # 4. Evasion when threats exist
        aim_angle = shot.angle if (shot is not None and not in_danger) else None
        if threat.immediate_danger or threat.laser_threats:
            move, turn, _ = evaluate_evasion_actions(
                obs,
                self.nav,
                self.params,
                threat,
                goal_x=wx,
                goal_y=wy,
                desired_aim_angle=aim_angle,
                aim_weight=24.0,
                rollout_steps=5,
                step_mult=2,
                hazard_cells=hazard,
                warning_cells=warning,
            )
            return Action(move=move, turn=turn, fire=want_fire, use_item=want_use_item)  # type: ignore[arg-type]

        # 5. Aim & fire
        if shot is not None and not in_danger:
            diff = wrap_angle(shot.angle - me.angle)
            turn = 1 if diff > 0.06 else (-1 if diff < -0.06 else 0)
            target_e = next((e for e in non_invuln if e.id == shot.target_id), None)
            move = 0
            if target_e is not None:
                ed = math.hypot(target_e.x - me.x, target_e.y - me.y)
                if ed > cs * 2.4 and abs(diff) < 0.45 and shot.is_direct:
                    move = 1
                elif ed < cs * 0.9 and abs(diff) < 0.5 and not has_shotgun(obs):
                    move = -1
            return Action(move=move, turn=turn, fire=want_fire, use_item=want_use_item)  # type: ignore[arg-type]

        # 6. Smooth chase
        move, turn = steer_to_point(me.x, me.y, me.angle, wx, wy, allow_reverse=True)
        return Action(move=move, turn=turn, fire=want_fire, use_item=want_use_item)  # type: ignore[arg-type]

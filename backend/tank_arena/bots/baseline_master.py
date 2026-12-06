from __future__ import annotations

import math
import time
from typing import Any

from tank_arena.sdk import Action, BaseBot, Observation, PowerUpView, TankView

from ._combat import (
    EnemyTracker,
    ShotSolution,
    can_fire_now,
    check_current_aim_bullet_hit,
    effective_hp,
    get_enemies,
    has_laser_ready,
    has_shield,
    has_shotgun,
    held_item_id,
    is_charging_laser,
    should_activate_held_item,
    solve_best_bullet_shot,
    solve_best_laser_shot,
)
from ._evade import ThreatPredictor, evaluate_evasion_actions
from ._nav import Cell, MazeNav, best_topology_cells, steer_to_point
from ._params import BotParams, wrap_angle


class MasterBot(BaseBot):
    """High-tier baseline ('大师'): long-horizon dodge, 1-2 bounce bank shots, weapon & mode mastery."""

    name = "大师"

    def __init__(self) -> None:
        self.params: BotParams = BotParams()
        self.nav: MazeNav = MazeNav()
        self.tracker: EnemyTracker = EnemyTracker()
        self.predictor: ThreatPredictor = ThreatPredictor()
        self._strafe_sign: int = 1
        self._strafe_switch_tick: int = 0

    def on_round_start(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        self.params = BotParams.from_round_config(config)
        self.nav.reset()
        self.tracker.reset()
        self.predictor.reset()
        self._strafe_sign = 1
        self._strafe_switch_tick = 0

    def _powerup_value(self, pu: PowerUpView, obs: Observation, is_ffa: bool) -> float:
        me = obs.self_tank
        held = held_item_id(obs)
        # Avoid overwriting an already-held valuable item unless it's about to expire
        held_fresh = me.held_item is not None and me.held_item.remaining_time > 5.0
        hp_low = me.hp <= 1 and has_shield(me) == 0
        if pu.item_type == "shield":
            if held == "shield" and held_fresh:
                return 0.2
            if held == "laser" and held_fresh and not hp_low:
                return 0.4
            return 2.4 if (is_ffa or hp_low) else 1.6
        if pu.item_type == "laser":
            if held == "laser" and held_fresh:
                return 0.15
            return 2.4 if is_ffa else 2.2
        if pu.item_type == "shotgun":
            if (held == "shotgun" and held_fresh) or has_shotgun(obs):
                return 0.3
            if held == "laser" and held_fresh:
                return 0.35
            return 2.0 if is_ffa else 2.5
        return 1.0

    def _select_primary_enemy(
        self,
        obs: Observation,
        enemies: list[TankView],
        is_ffa: bool,
        danger: set[Cell],
    ) -> TankView:
        me = obs.self_tank
        cs = self.nav.cell_size

        def _cost(e: TankView) -> float:
            d = math.hypot(e.x - me.x, e.y - me.y) / cs
            ehp = effective_hp(e)
            score = d + ehp * (0.75 if self.params.tank_max_hp > 1 else 0.55)
            if e.invuln:
                score += 4.5
            # Immobile charging enemy laser is a prime target
            if e.active_weapon is not None and e.active_weapon.charge_timer > 0.0:
                score -= 1.3
            if is_ffa and self.nav.cell_of(e.x, e.y) in danger:
                score += 2.8
            if ehp == 1 and d < 3.5:
                score -= 0.7
            return score

        return min(enemies, key=_cost)

    def _should_fire_bullet(
        self,
        obs: Observation,
        shot: ShotSolution,
        is_dm: bool,
    ) -> bool:
        me = obs.self_tank
        # In deathmatch, only preserve spawn invuln if shot is very long/low-probability
        if is_dm and me.invuln and me.invuln_timer > 0.35:
            if shot.flight_time > 0.55:
                return False

        # Dynamic angular tolerance based on target distance + discrete turn step
        est_dist = max(35.0, shot.flight_time * self.params.bullet_speed)
        hit_half_ang = math.atan2(self.params.bullet_hit_radius * 0.85, est_dist)
        tol = max(0.075, min(0.20, hit_half_ang))
        if not shot.is_direct:
            tol = max(0.07, min(0.11, tol))
        if has_shotgun(obs):
            tol = max(tol, 0.16)
        return abs(wrap_angle(shot.angle - me.angle)) <= tol

    def act(self, obs: Observation) -> Action:
        me = obs.self_tank
        if not me.alive or is_charging_laser(obs):
            return Action()

        t0 = time.perf_counter()
        deadline = t0 + 0.0070  # Soft budget leaving ~8ms cushion below 15ms timeout

        self.nav.sync(obs)
        self.tracker.update(obs, self.params)

        cs = self.nav.cell_size
        tick = obs.match.tick
        is_ffa = obs.match.mode_id == "free_for_all"
        is_dm = obs.match.mode_id == "deathmatch"
        no_self_dmg = not self.params.self_damage_enabled
        # Short self-safety horizon prevents close-range rebound suicides without vetoing medium/long kills
        self_safety_h = 0.0 if no_self_dmg else 0.58

        hazard = set(obs.hazard_cells)
        warning = set(obs.warning_cells)
        danger = hazard | warning
        my_cell = self.nav.cell_of(me.x, me.y)
        in_danger = my_cell in danger

        if tick >= self._strafe_switch_tick:
            self._strafe_sign = -self._strafe_sign
            self._strafe_switch_tick = tick + 28

        # 1. Long-horizon threat prediction (cached multi-bounce bullets + charging lasers)
        threat = self.predictor.build_threat_field(
            obs,
            self.nav,
            self.params,
            horizon=1.85,
            max_bullet_dist=cs * 7.5,
        )

        enemies = get_enemies(obs)
        non_invuln = [e for e in enemies if not e.invuln]
        enemy_positions = tuple((e.x, e.y) for e in enemies)

        # 2. Compute firing & pre-aiming solution (even during brief fire_cooldown so barrel stays locked!)
        shot: ShotSolution | None = None
        want_fire = False
        laser_ready = has_laser_ready(obs)
        fire_ready = can_fire_now(obs)
        has_ordinance = me.ammo > 0 or laser_ready

        if has_ordinance and non_invuln:
            if laser_ready:
                local_w = self.nav.local_walls(me.x, me.y, cs * 2.0)
                safe_charge = (my_cell not in hazard) and self.predictor.is_stationary_safe(
                    me.x,
                    me.y,
                    self.params.laser_charge_duration + 0.06,
                    threat,
                    local_w,
                    self.params,
                    margin=7.0,
                )
                shot = solve_best_laser_shot(
                    obs,
                    self.nav,
                    self.params,
                    non_invuln,
                    allow_bounces=True,
                    sweep_samples=24,
                    deadline=deadline,
                )
                if (
                    shot is not None
                    and safe_charge
                    and abs(wrap_angle(shot.angle - me.angle)) < 0.06
                ):
                    return Action(move=0, turn=0, fire=False, use_item=True)
            else:
                # Zero-latency snap shot on current heading (direct OR up to 2 bounces!)
                snap = (
                    check_current_aim_bullet_hit(
                        obs,
                        self.nav,
                        self.params,
                        non_invuln,
                        max_bounces=2,
                        max_flight_time=1.45,
                        self_safety_horizon=self_safety_h,
                    )
                    if fire_ready
                    else None
                )
                if snap is not None and self._should_fire_bullet(obs, snap, is_dm):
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
                        allow_2_bounce=True,
                        lead_scale=1.0,
                        bounce_lead_scale=0.7,
                        self_safety_horizon=self_safety_h,
                        deadline=deadline,
                    )
                    if fire_ready and shot is not None and self._should_fire_bullet(obs, shot, is_dm):
                        want_fire = True

        want_use_item = should_activate_held_item(
            obs,
            self.nav,
            self.params,
            enemies,
            under_threat=(threat.immediate_danger or bool(threat.laser_threats)),
            has_shot_opportunity=want_fire,
        )

        # 3. Mode-aware tactical goal selection
        gx, gy = self.nav.center_of(obs.safe_center)
        ideal_dist: float | None = None

        if in_danger:
            safe_cell = self.nav.find_nearest_safe_cell(my_cell, hazard, warning, obs.safe_center)
            gx, gy = self.nav.center_of(safe_cell)
        elif not enemies:
            gx, gy = self.nav.center_of(obs.safe_center)
        else:
            primary = self._select_primary_enemy(obs, enemies, is_ffa, danger)
            primary_dist = math.hypot(primary.x - me.x, primary.y - me.y)

            # Evaluate powerups
            chosen_pu: PowerUpView | None = None
            best_pu_score = 0.0
            if obs.powerups and not (is_dm and me.invuln and me.invuln_timer > 0.35 and primary_dist < cs * 2.2):
                for pu in obs.powerups:
                    if self.nav.cell_of(pu.x, pu.y) in danger:
                        continue
                    pu_dist = math.hypot(pu.x - me.x, pu.y - me.y) / cs
                    if pu_dist > 3.8:
                        continue
                    val = self._powerup_value(pu, obs, is_ffa)
                    closest_enemy_to_pu = min(math.hypot(pu.x - e.x, pu.y - e.y) / cs for e in enemies)
                    if closest_enemy_to_pu + 0.5 < pu_dist:
                        val *= 0.4
                    pu_score = val / (0.6 + pu_dist)
                    if pu_score > best_pu_score and pu_score > 0.58:
                        best_pu_score = pu_score
                        chosen_pu = pu

            if is_dm and me.invuln and me.invuln_timer > 0.30 and non_invuln:
                rush_target = min(non_invuln, key=lambda e: math.hypot(e.x - me.x, e.y - me.y))
                gx, gy = rush_target.x, rush_target.y
                ideal_dist = cs * 0.9
            elif chosen_pu is not None:
                gx, gy = chosen_pu.x, chosen_pu.y
            elif is_ffa:
                late_flood = obs.match.time_left <= self.params.ffa_flood_window_sec + 4.0
                if (
                    obs.final_showdown
                    or obs.match.time_left
                    <= self.params.ffa_final_showdown_window_sec + self.params.ffa_final_showdown_blink_sec
                ):
                    gx, gy = primary.x, primary.y
                    ideal_dist = cs * 2.3
                elif len(enemies) >= 2 and late_flood and primary_dist > cs * 3.0:
                    ctrl_cell = best_topology_cells(self.nav, obs.safe_center, danger, enemy_positions)
                    gx, gy = self.nav.center_of(ctrl_cell)
                    ideal_dist = cs * 2.0
                else:
                    gx, gy = primary.x, primary.y
                    ideal_dist = cs * (1.7 if (has_shield(me) > 0 or self.params.tank_max_hp >= 3) else 2.0)
            else:
                # Deathmatch: relentless hunting
                gx, gy = primary.x, primary.y
                ideal_dist = cs * (1.3 if (has_shotgun(obs) or has_shield(me) > 0 or no_self_dmg) else 1.65)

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

        # 4. Run 9-action kinematics rollout when bullets/lasers actually threaten us
        #    When not in immediate lethal danger, strongly weight aiming so we kill while dodging!
        aim_angle = shot.angle if (shot is not None and not in_danger) else None
        ttc_thresh = 1.35 if is_ffa else 1.05
        need_evade = (
            threat.immediate_danger
            or bool(threat.laser_threats)
            or (bool(threat.bullet_segs) and threat.min_ttc < ttc_thresh)
        )
        if need_evade:
            rem_ms = (deadline - time.perf_counter()) * 1000.0
            r_steps = 9 if rem_ms > 2.2 else 6
            aim_w = 22.0 if threat.immediate_danger else 72.0
            move, turn, _ = evaluate_evasion_actions(
                obs,
                self.nav,
                self.params,
                threat,
                goal_x=wx,
                goal_y=wy,
                desired_aim_angle=aim_angle,
                aim_weight=aim_w,
                rollout_steps=r_steps,
                step_mult=2,
                hazard_cells=hazard,
                warning_cells=warning,
                prefer_degree=is_ffa,
                enemy_positions=enemy_positions,
                ideal_enemy_dist=ideal_dist,
            )
            return Action(move=move, turn=turn, fire=want_fire, use_item=want_use_item)  # type: ignore[arg-type]

        # 5. Crisp offensive aim lock & spacing when we have a shot solution
        if shot is not None and not in_danger:
            diff = wrap_angle(shot.angle - me.angle)
            # In Deathmatch or during early cooldown on a bank shot, keep chasing instead of stalling
            if (not fire_ready) and (not shot.is_direct) and me.fire_cooldown > 0.09:
                move, turn = steer_to_point(me.x, me.y, me.angle, wx, wy, allow_reverse=True)
                return Action(move=move, turn=turn, fire=False, use_item=want_use_item)  # type: ignore[arg-type]

            turn = 1 if diff > 0.045 else (-1 if diff < -0.045 else 0)
            target_e = next((e for e in non_invuln if e.id == shot.target_id), None)
            move = 0
            if target_e is not None:
                ed = math.hypot(target_e.x - me.x, target_e.y - me.y)
                fragile_1hp = me.hp <= 1 and has_shield(me) == 0
                if is_dm and me.invuln and me.invuln_timer > 0.30:
                    move = 1 if abs(diff) < 0.75 else 0
                elif shot.is_direct:
                    target_spacing = ideal_dist if ideal_dist is not None else cs * 1.75
                    if ed > target_spacing + cs * 0.25 and abs(diff) < 0.65:
                        move = 1
                    elif (
                        fragile_1hp
                        and is_ffa
                        and ed < cs * 1.55
                        and abs(diff) < 0.65
                        and not has_shotgun(obs)
                    ):
                        move = -1
                    elif ed < cs * 0.95 and abs(diff) < 0.65 and not has_shotgun(obs):
                        move = -1
            return Action(move=move, turn=turn, fire=want_fire, use_item=want_use_item)  # type: ignore[arg-type]

        # 6. Smooth tactical movement
        move, turn = steer_to_point(me.x, me.y, me.angle, wx, wy, allow_reverse=True)
        return Action(move=move, turn=turn, fire=want_fire, use_item=want_use_item)  # type: ignore[arg-type]

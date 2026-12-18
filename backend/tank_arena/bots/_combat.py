from __future__ import annotations

from dataclasses import dataclass
import math
import time
from typing import Sequence

from tank_arena.sdk import Observation, TankView
from tank_arena.sdk.physics import (
    CircleTarget,
    can_bullet_hit_target,
    can_laser_hit_target,
    segment_intersection,
    step_bullet_ccd,
    trace_laser_beam,
    trace_muzzle_spawn,
)

from ._nav import MazeNav, segment_hits_any_wall
from ._params import BotParams, FastWall, wrap_angle


@dataclass(frozen=True)
class ShotSolution:
    angle: float
    bounces: int
    flight_time: float
    target_id: str
    score: float
    is_laser: bool = False
    is_direct: bool = True


class EnemyTracker:
    """Tracks smoothed enemy velocities across ticks, resetting cleanly on respawn."""

    def __init__(self) -> None:
        # tank_id -> (x, y, vx, vy, last_tick)
        self._state: dict[str, tuple[float, float, float, float, int]] = {}

    def reset(self) -> None:
        self._state.clear()

    def update(self, obs: Observation, params: BotParams) -> None:
        tick = obs.match.tick
        dt = params.dt
        max_step = params.forward_speed * dt * 2.5
        seen: set[str] = set()
        for t in obs.tanks:
            if not t.alive:
                self._state.pop(t.id, None)
                continue
            seen.add(t.id)
            prev = self._state.get(t.id)
            if prev is None:
                self._state[t.id] = (t.x, t.y, 0.0, 0.0, tick)
                continue
            px, py, pvx, pvy, ptick = prev
            dticks = tick - ptick
            if dticks <= 0 or dticks > 6:
                self._state[t.id] = (t.x, t.y, 0.0, 0.0, tick)
                continue
            dx = t.x - px
            dy = t.y - py
            if math.hypot(dx, dy) > max_step * dticks:
                # Respawn / teleport jump
                self._state[t.id] = (t.x, t.y, 0.0, 0.0, tick)
                continue
            step_t = dticks * dt
            ivx = dx / step_t
            ivy = dy / step_t
            alpha = 0.45
            vx = pvx * (1.0 - alpha) + ivx * alpha
            vy = pvy * (1.0 - alpha) + ivy * alpha
            self._state[t.id] = (t.x, t.y, vx, vy, tick)

        for tid in list(self._state.keys()):
            if tid not in seen:
                del self._state[tid]

    def velocity_of(self, tank_id: str) -> tuple[float, float]:
        st = self._state.get(tank_id)
        if st is None:
            return (0.0, 0.0)
        return (st[2], st[3])


def get_enemies(obs: Observation) -> list[TankView]:
    me = obs.self_tank
    return [
        t
        for t in obs.tanks
        if t.alive and t.id != me.id and (t.team_id is None or t.team_id != me.team_id)
    ]


def has_shield(tank: TankView) -> int:
    for b in tank.buffs:
        if b.id == "shield" and b.stacks > 0:
            return b.stacks
    return 0


def effective_hp(tank: TankView) -> int:
    return tank.hp + has_shield(tank)


def held_item_id(obs: Observation) -> str | None:
    hi = obs.self_tank.held_item
    if hi is None or hi.remaining_time <= 0.0:
        return None
    return hi.id


def has_laser_ready(obs: Observation) -> bool:
    return held_item_id(obs) == "laser" and not is_charging_laser(obs)


def is_charging_laser(obs: Observation) -> bool:
    return obs.self_tank.is_charging_laser


def has_shotgun(obs: Observation) -> bool:
    aw = obs.self_tank.active_weapon
    return aw is not None and aw.id == "shotgun" and aw.remaining_time > 0.0


def can_fire_now(obs: Observation) -> bool:
    me = obs.self_tank
    if not me.alive or is_charging_laser(obs):
        return False
    if me.fire_cooldown > 0.0:
        return False
    return me.ammo > 0


def should_activate_held_item(
    obs: Observation,
    nav: MazeNav,
    params: BotParams,
    enemies: Sequence[TankView],
    *,
    under_threat: bool = False,
    has_shot_opportunity: bool = False,
) -> bool:
    """Decide whether to activate a held non-laser item (shield or shotgun) now."""
    me = obs.self_tank
    hi = me.held_item
    if hi is None or hi.remaining_time <= 0.0 or is_charging_laser(obs):
        return False

    cs = nav.cell_size
    if hi.id == "shield":
        if has_shield(me) > 0:
            return hi.remaining_time <= 0.8
        if under_threat or hi.remaining_time <= 1.2:
            return True
        for e in enemies:
            d = math.hypot(e.x - me.x, e.y - me.y)
            if d < cs * 2.2 and nav.has_los(me.x, me.y, e.x, e.y):
                return True
        return False

    if hi.id == "shotgun":
        if has_shotgun(obs):
            return hi.remaining_time <= 0.8
        if hi.remaining_time <= 1.2:
            return True
        if me.ammo <= 0:
            return False
        if has_shot_opportunity:
            return True
        for e in enemies:
            if e.invuln:
                continue
            d = math.hypot(e.x - me.x, e.y - me.y)
            if d < cs * 3.2 and nav.has_los(me.x, me.y, e.x, e.y):
                return True
        return False

    return False


def solve_intercept_time(
    me_x: float,
    me_y: float,
    tx: float,
    ty: float,
    tvx: float,
    tvy: float,
    bullet_speed: float,
    max_lead_time: float = 1.15,
) -> float:
    """Solve quadratic intercept time for a moving target."""
    rx = tx - me_x
    ry = ty - me_y
    a = tvx * tvx + tvy * tvy - bullet_speed * bullet_speed
    b = 2.0 * (rx * tvx + ry * tvy)
    c = rx * rx + ry * ry
    if abs(a) < 1e-6:
        t = -c / b if abs(b) > 1e-6 else 0.0
    else:
        disc = b * b - 4.0 * a * c
        if disc < 0.0:
            t = math.hypot(rx, ry) / max(1.0, bullet_speed)
        else:
            sqrt_d = math.sqrt(disc)
            t1 = (-b - sqrt_d) / (2.0 * a)
            t2 = (-b + sqrt_d) / (2.0 * a)
            cands = [v for v in (t1, t2) if v > 0.0]
            t = min(cands) if cands else 0.0
    return max(0.0, min(max_lead_time, t))


def reflect_point_across_wall(px: float, py: float, w: FastWall) -> tuple[float, float] | None:
    inv_len_sq = w.inv_len_sq
    if inv_len_sq == 0.0:
        return None
    wx = w.wx
    wy = w.wy
    proj = ((px - w.x1) * wx + (py - w.y1) * wy) * inv_len_sq
    fx = w.x1 + proj * wx
    fy = w.y1 + proj * wy
    return (2.0 * fx - px, 2.0 * fy - py)


def verify_bullet_shot(
    me_x: float,
    me_y: float,
    angle: float,
    self_id: str,
    target_circle: CircleTarget,
    walls: Sequence[FastWall],
    params: BotParams,
    *,
    max_flight_time: float = 1.6,
    max_bounces_allowed: int = 2,
    check_self_safety_horizon: float = 0.9,
) -> tuple[bool, int, float]:
    """Verify via exact 1:1 physics whether firing at `angle` hits `target_circle` safely.

    Returns (hits_safely, bounces_used, flight_time).
    """
    spawn = trace_muzzle_spawn(
        me_x,
        me_y,
        angle,
        params.barrel_length,
        params.bullet_speed,
        params.bullet_max_bounces,
        walls,
        targets=(target_circle,),
        bullet_radius=params.bullet_radius,
        max_substeps=params.ccd_max_substeps,
    )
    if spawn.hit_target_id == target_circle.target_id:
        return (True, spawn.bounce_count, 0.0)
    if spawn.destroyed:
        return (False, spawn.bounce_count, 999.0)
    if spawn.bounce_count > max_bounces_allowed:
        return (False, spawn.bounce_count, 999.0)

    # Reject muzzle bounce heading right back into self when self-damage is on
    if params.self_damage_enabled and spawn.bounce_count > 0:
        to_self_dot = (me_x - spawn.x) * spawn.vx + (me_y - spawn.y) * spawn.vy
        if to_self_dot > 0.0 and math.hypot(me_x - spawn.x, me_y - spawn.y) < params.tank_radius * 2.5:
            return (False, spawn.bounce_count, 999.0)

    self_circle = CircleTarget(self_id, me_x, me_y, params.tank_radius + 3.5)
    targets = (target_circle, self_circle) if params.self_damage_enabled else (target_circle,)
    base_bounces = spawn.bounce_count

    def _target_filter(tid: str, b_so_far: int, elapsed_t: float) -> bool:
        return can_bullet_hit_target(
            tid,
            self_id,
            base_bounces + b_so_far,
            elapsed_t,
            params.self_damage_enabled,
            params.self_damage_grace,
        )

    bounces_budget = min(spawn.bounces_left, max_bounces_allowed - base_bounces)
    step = step_bullet_ccd(
        spawn.x,
        spawn.y,
        spawn.vx,
        spawn.vy,
        bounces_budget,
        walls,
        dt=max_flight_time,
        targets=targets,
        bullet_radius=params.bullet_radius,
        max_substeps=max(2, bounces_budget + 2),
        target_filter=_target_filter,
    )
    if step.hit_target_id != target_circle.target_id:
        return (False, base_bounces + step.bounces_this_step, 999.0)

    # Compute exact flight time from polyline length
    total_dist = 0.0
    pts = step.path_points
    for i in range(len(pts) - 1):
        total_dist += math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
    flight_t = total_dist / max(1.0, params.bullet_speed)
    bounces_used = base_bounces + step.bounces_this_step

    # Extra safety check: if enemy dodges a medium/long shot, will our bullet bounce back into us?
    if params.self_damage_enabled and check_self_safety_horizon > 0.0 and flight_t > 0.22:
        if not is_bullet_angle_self_safe(
            me_x,
            me_y,
            angle,
            self_id,
            walls,
            params,
            horizon=min(check_self_safety_horizon, max(0.38, flight_t * 0.85)),
        ):
            return (False, bounces_used, 999.0)

    return (True, bounces_used, flight_t)


def is_bullet_angle_self_safe(
    me_x: float,
    me_y: float,
    angle: float,
    self_id: str,
    walls: Sequence[FastWall],
    params: BotParams,
    *,
    horizon: float = 0.85,
    extra_self_radius: float = 4.0,
) -> bool:
    """Return True if firing a bullet at `angle` won't immediately rebound into self."""
    spawn = trace_muzzle_spawn(
        me_x,
        me_y,
        angle,
        params.barrel_length,
        params.bullet_speed,
        params.bullet_max_bounces,
        walls,
        targets=(),
        bullet_radius=params.bullet_radius,
        max_substeps=params.ccd_max_substeps,
    )
    if spawn.destroyed:
        return False
    if not params.self_damage_enabled:
        return True

    if spawn.bounce_count > 0:
        d_spawn = math.hypot(spawn.x - me_x, spawn.y - me_y)
        if d_spawn < params.bullet_hit_radius + extra_self_radius:
            return False
        to_self_dot = (me_x - spawn.x) * spawn.vx + (me_y - spawn.y) * spawn.vy
        if to_self_dot > 0.0:
            return False

    self_circle = CircleTarget(self_id, me_x, me_y, params.tank_radius + extra_self_radius)
    base_bounces = spawn.bounce_count

    def _self_filter(tid: str, b_so_far: int, elapsed_t: float) -> bool:
        return can_bullet_hit_target(
            tid,
            self_id,
            base_bounces + b_so_far,
            elapsed_t,
            True,
            params.self_damage_grace,
        )

    step = step_bullet_ccd(
        spawn.x,
        spawn.y,
        spawn.vx,
        spawn.vy,
        spawn.bounces_left,
        walls,
        dt=horizon,
        targets=(self_circle,),
        bullet_radius=params.bullet_radius,
        max_substeps=max(2, spawn.bounces_left + 2),
        target_filter=_self_filter,
    )
    return step.hit_target_id is None


def check_current_aim_bullet_hit(
    obs: Observation,
    nav: MazeNav,
    params: BotParams,
    enemies: Sequence[TankView],
    *,
    max_bounces: int = 2,
    max_flight_time: float = 1.4,
    self_safety_horizon: float = 0.85,
) -> ShotSolution | None:
    """Fast check: if we pull the trigger at our CURRENT angle right now, do we hit an enemy safely?"""
    me = obs.self_tank
    walls = nav.compiled_walls
    valid_enemies = [e for e in enemies if not e.invuln]
    if not valid_enemies:
        return None

    spawn = trace_muzzle_spawn(
        me.x,
        me.y,
        me.angle,
        params.barrel_length,
        params.bullet_speed,
        params.bullet_max_bounces,
        walls,
        targets=tuple(CircleTarget(e.id, e.x, e.y, params.tank_radius) for e in valid_enemies),
        bullet_radius=params.bullet_radius,
        max_substeps=params.ccd_max_substeps,
    )
    if spawn.hit_target_id is not None:
        return ShotSolution(
            angle=me.angle,
            bounces=spawn.bounce_count,
            flight_time=0.0,
            target_id=spawn.hit_target_id,
            score=1000.0,
            is_direct=spawn.bounce_count == 0,
        )
    if spawn.destroyed or spawn.bounce_count > max_bounces:
        return None
    if params.self_damage_enabled and spawn.bounce_count > 0:
        if (me.x - spawn.x) * spawn.vx + (me.y - spawn.y) * spawn.vy > 0.0:
            return None

    targets: list[CircleTarget] = [
        CircleTarget(e.id, e.x, e.y, params.tank_radius - 1.5) for e in valid_enemies
    ]
    if params.self_damage_enabled:
        targets.append(CircleTarget(me.id, me.x, me.y, params.tank_radius + 4.0))

    base_bounces = spawn.bounce_count

    def _flt(tid: str, b_so_far: int, elapsed_t: float) -> bool:
        return can_bullet_hit_target(
            tid,
            me.id,
            base_bounces + b_so_far,
            elapsed_t,
            params.self_damage_enabled,
            params.self_damage_grace,
        )

    bounces_budget = min(spawn.bounces_left, max_bounces - base_bounces)
    step = step_bullet_ccd(
        spawn.x,
        spawn.y,
        spawn.vx,
        spawn.vy,
        bounces_budget,
        walls,
        dt=max_flight_time,
        targets=targets,
        bullet_radius=params.bullet_radius,
        max_substeps=max(2, bounces_budget + 2),
        target_filter=_flt,
    )
    if step.hit_target_id is None or step.hit_target_id == me.id:
        return None

    pts = step.path_points
    total_dist = sum(
        math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
        for i in range(len(pts) - 1)
    )
    flight_t = total_dist / max(1.0, params.bullet_speed)
    if params.self_damage_enabled and flight_t > 0.28 and self_safety_horizon > 0.0:
        if not is_bullet_angle_self_safe(
            me.x, me.y, me.angle, me.id, walls, params, horizon=self_safety_horizon
        ):
            return None

    bounces = base_bounces + step.bounces_this_step
    return ShotSolution(
        angle=me.angle,
        bounces=bounces,
        flight_time=flight_t,
        target_id=step.hit_target_id,
        score=500.0 - bounces * 60.0 - flight_t * 100.0,
        is_direct=(bounces == 0),
    )


def solve_best_bullet_shot(
    obs: Observation,
    nav: MazeNav,
    params: BotParams,
    tracker: EnemyTracker,
    enemies: Sequence[TankView],
    *,
    allow_1_bounce: bool = True,
    allow_2_bounce: bool = False,
    lead_scale: float = 1.0,
    bounce_lead_scale: float = 0.65,
    self_safety_horizon: float = 0.85,
    deadline: float | None = None,
) -> ShotSolution | None:
    """Find best direct lead shot or 1-2 bounce mirror bank shot across enemies."""
    me = obs.self_tank
    walls = nav.walls
    cwalls = nav.compiled_walls
    valid_enemies = [e for e in enemies if not e.invuln]
    if not valid_enemies:
        return None

    # Sort enemies by tactical priority (closer, lower effective HP)
    valid_enemies.sort(key=lambda e: math.hypot(e.x - me.x, e.y - me.y) + effective_hp(e) * 45.0)
    best: ShotSolution | None = None
    cs = nav.cell_size

    # 1. Direct lead-aiming shots
    for enemy in valid_enemies[:3]:
        tvx, tvy = tracker.velocity_of(enemy.id)
        t_lead = solve_intercept_time(
            me.x, me.y, enemy.x, enemy.y, tvx, tvy, params.bullet_speed, max_lead_time=1.0
        ) * lead_scale
        px = max(params.tank_radius, min(nav.arena_width - params.tank_radius, enemy.x + tvx * t_lead))
        py = max(params.tank_radius, min(nav.arena_height - params.tank_radius, enemy.y + tvy * t_lead))
        # If lead point went through a wall from enemy, clamp back to current enemy position
        if segment_hits_any_wall(enemy.x, enemy.y, px, py, cwalls):
            px, py = enemy.x, enemy.y

        ang = math.atan2(py - me.y, px - me.x)
        target_c = CircleTarget(enemy.id, px, py, max(8.0, params.tank_radius - 2.0))
        ok, bounces, ft = verify_bullet_shot(
            me.x,
            me.y,
            ang,
            me.id,
            target_c,
            cwalls,
            params,
            max_flight_time=min(1.6, t_lead + 0.45),
            max_bounces_allowed=0,
            check_self_safety_horizon=self_safety_horizon,
        )
        if ok:
            turn_pen = abs(wrap_angle(ang - me.angle)) / max(0.5, params.turn_speed)
            hp_bonus = 90.0 if effective_hp(enemy) == 1 else (35.0 if effective_hp(enemy) == 2 else 0.0)
            score = 600.0 + hp_bonus - ft * 180.0 - turn_pen * 140.0
            if best is None or score > best.score:
                best = ShotSolution(
                    angle=ang,
                    bounces=bounces,
                    flight_time=ft,
                    target_id=enemy.id,
                    score=score,
                    is_direct=True,
                )

    # If we already have a crisp, fast direct shot, return immediately
    if best is not None and best.flight_time < 0.75 and abs(wrap_angle(best.angle - me.angle)) < 0.9:
        return best

    if not allow_1_bounce:
        return best

    # 2. Mirror-wall 1-bounce bank shots
    for enemy in valid_enemies[:2]:
        if deadline is not None and time.perf_counter() > deadline:
            break
        dist_e = math.hypot(enemy.x - me.x, enemy.y - me.y)
        if dist_e > cs * 5.2:
            continue
        tvx, tvy = tracker.velocity_of(enemy.id)

        pad = cs * 1.4
        min_x = min(me.x, enemy.x) - pad
        max_x = max(me.x, enemy.x) + pad
        min_y = min(me.y, enemy.y) - pad
        max_y = max(me.y, enemy.y) + pad
        cand_walls = [
            w
            for w in walls
            if w.max_x >= min_x and w.min_x <= max_x and w.max_y >= min_y and w.min_y <= max_y
        ]

        for w in cand_walls:
            if deadline is not None and time.perf_counter() > deadline:
                break
            ref = reflect_point_across_wall(enemy.x, enemy.y, w)
            if ref is None:
                continue
            rx, ry = ref
            vdist = math.hypot(rx - me.x, ry - me.y)
            if vdist > params.bullet_speed * 1.45 or vdist < 25.0:
                continue
            # Quick check: ray from me to virtual target must cross w
            hit_w = segment_intersection(me.x, me.y, rx - me.x, ry - me.y, w.x1, w.y1, w.x2, w.y2)
            if hit_w is None or not (1e-4 < hit_w[0] < 1.0 - 1e-4):
                continue

            # Optional lead adjustment on the bank shot
            t_est = min(0.85, vdist / max(1.0, params.bullet_speed))
            lx = enemy.x + tvx * t_est * bounce_lead_scale
            ly = enemy.y + tvy * t_est * bounce_lead_scale
            if segment_hits_any_wall(enemy.x, enemy.y, lx, ly, cwalls):
                lx, ly = enemy.x, enemy.y
            ref_lead = reflect_point_across_wall(lx, ly, w)
            if ref_lead is not None:
                rx, ry = ref_lead
            ang = math.atan2(ry - me.y, rx - me.x)

            target_c = CircleTarget(enemy.id, lx, ly, max(8.0, params.tank_radius - 2.0))
            ok, bounces, ft = verify_bullet_shot(
                me.x,
                me.y,
                ang,
                me.id,
                target_c,
                cwalls,
                params,
                max_flight_time=min(1.6, vdist / max(1.0, params.bullet_speed) + 0.3),
                max_bounces_allowed=1,
                check_self_safety_horizon=self_safety_horizon,
            )
            if ok:
                turn_pen = abs(wrap_angle(ang - me.angle)) / max(0.5, params.turn_speed)
                hp_bonus = 75.0 if effective_hp(enemy) == 1 else 20.0
                score = 460.0 + hp_bonus - ft * 165.0 - turn_pen * 135.0
                if best is None or score > best.score:
                    best = ShotSolution(
                        angle=ang,
                        bounces=bounces,
                        flight_time=ft,
                        target_id=enemy.id,
                        score=score,
                        is_direct=(bounces == 0),
                    )

        # 3. 2-bounce mirror pairs (Master tier) when no good 0/1-bounce shot exists
        if allow_2_bounce and (best is None or best.score < 260.0) and dist_e < cs * 3.8:
            near_me = sorted(
                cand_walls,
                key=lambda w: math.hypot((w.x1 + w.x2) * 0.5 - me.x, (w.y1 + w.y2) * 0.5 - me.y),
            )[:7]
            near_en = sorted(
                cand_walls,
                key=lambda w: math.hypot((w.x1 + w.x2) * 0.5 - enemy.x, (w.y1 + w.y2) * 0.5 - enemy.y),
            )[:7]
            target_c = CircleTarget(enemy.id, enemy.x, enemy.y, max(8.0, params.tank_radius - 2.0))
            for w1 in near_me:
                if deadline is not None and time.perf_counter() > deadline:
                    break
                for w2 in near_en:
                    if w1 is w2:
                        continue
                    p2 = reflect_point_across_wall(enemy.x, enemy.y, w2)
                    if p2 is None:
                        continue
                    p12 = reflect_point_across_wall(p2[0], p2[1], w1)
                    if p12 is None:
                        continue
                    vdist = math.hypot(p12[0] - me.x, p12[1] - me.y)
                    if vdist > params.bullet_speed * 1.55:
                        continue
                    hit1 = segment_intersection(
                        me.x, me.y, p12[0] - me.x, p12[1] - me.y, w1.x1, w1.y1, w1.x2, w1.y2
                    )
                    if hit1 is None or not (1e-4 < hit1[0] < 1.0 - 1e-4):
                        continue
                    hx1 = me.x + (p12[0] - me.x) * hit1[0]
                    hy1 = me.y + (p12[1] - me.y) * hit1[0]
                    hit2 = segment_intersection(
                        hx1, hy1, p2[0] - hx1, p2[1] - hy1, w2.x1, w2.y1, w2.x2, w2.y2
                    )
                    if hit2 is None or not (1e-4 < hit2[0] < 1.0 - 1e-4):
                        continue
                    ang = math.atan2(p12[1] - me.y, p12[0] - me.x)
                    ok, bounces, ft = verify_bullet_shot(
                        me.x,
                        me.y,
                        ang,
                        me.id,
                        target_c,
                        cwalls,
                        params,
                        max_flight_time=min(1.7, vdist / max(1.0, params.bullet_speed) + 0.3),
                        max_bounces_allowed=2,
                        check_self_safety_horizon=self_safety_horizon,
                    )
                    if ok:
                        turn_pen = abs(wrap_angle(ang - me.angle)) / max(0.5, params.turn_speed)
                        score = 340.0 - ft * 150.0 - turn_pen * 130.0
                        if best is None or score > best.score:
                            best = ShotSolution(
                                angle=ang,
                                bounces=bounces,
                                flight_time=ft,
                                target_id=enemy.id,
                                score=score,
                                is_direct=False,
                            )

    return best


def solve_best_laser_shot(
    obs: Observation,
    nav: MazeNav,
    params: BotParams,
    enemies: Sequence[TankView],
    *,
    allow_bounces: bool = True,
    sweep_samples: int = 0,
    deadline: float | None = None,
) -> ShotSolution | None:
    """Find best safe laser angle (direct, 1-bounce mirror, or multi-bounce sweep)."""
    me = obs.self_tank
    cwalls = nav.compiled_walls
    # 激光蓄力后才结算，直线外推会穿墙时保留当前落点作为保守估计。
    duration = params.laser_charge_duration
    valid_enemies = []
    for e in enemies:
        if e.invuln:
            continue
        x = e.x + math.cos(e.angle) * e.speed * duration
        y = e.y + math.sin(e.angle) * e.speed * duration
        if not segment_hits_any_wall(e.x, e.y, x, y, cwalls):
            e = e.model_copy(update={"x": x, "y": y})
        valid_enemies.append(e)
    if not valid_enemies:
        return None

    laser_len = params.laser_max_length_cells * nav.cell_size
    max_b = params.laser_max_bounces if allow_bounces else 0
    targets: list[CircleTarget] = [
        CircleTarget(e.id, e.x, e.y, max(7.0, params.tank_radius - 1.5)) for e in valid_enemies
    ]
    if params.self_damage_enabled:
        targets.append(CircleTarget(me.id, me.x, me.y, params.tank_radius + 2.0))

    enemy_map = {e.id: e for e in valid_enemies}
    cand_angles: list[float] = [me.angle]
    for e in valid_enemies:
        cand_angles.append(math.atan2(e.y - me.y, e.x - me.x))

    if allow_bounces:
        # 1-bounce mirror candidates to closest 2 enemies
        near_enemies = sorted(valid_enemies, key=lambda e: math.hypot(e.x - me.x, e.y - me.y))[:2]
        for e in near_enemies:
            local_w = nav.local_walls(
                (me.x + e.x) * 0.5,
                (me.y + e.y) * 0.5,
                math.hypot(e.x - me.x, e.y - me.y) * 0.65 + nav.cell_size * 1.4,
            )
            for w in local_w:
                ref = reflect_point_across_wall(e.x, e.y, w)
                if ref is None:
                    continue
                hit_w = segment_intersection(me.x, me.y, ref[0] - me.x, ref[1] - me.y, w.x1, w.y1, w.x2, w.y2)
                if hit_w is not None and 1e-4 < hit_w[0] < 1.0 - 1e-4:
                    cand_angles.append(math.atan2(ref[1] - me.y, ref[0] - me.x))
        if sweep_samples > 0:
            step_a = math.tau / sweep_samples
            for k in range(sweep_samples):
                cand_angles.append(me.angle + k * step_a)

    best: ShotSolution | None = None
    for ang in cand_angles:
        if deadline is not None and time.perf_counter() > deadline:
            break
        trace = trace_laser_beam(
            me.x,
            me.y,
            ang,
            cwalls,
            targets=targets,
            max_length=laser_len,
            max_bounces=max_b,
        )
        if not trace.hits:
            continue
        self_hit = False
        hit_ids: list[str] = []
        min_seg = 99
        for h in trace.hits:
            if h.target_id == me.id:
                if can_laser_hit_target(me.id, me.id, h.segment_index, params.self_damage_enabled):
                    self_hit = True
                    break
            elif h.target_id not in hit_ids:
                hit_ids.append(h.target_id)
                min_seg = min(min_seg, h.segment_index)
        if self_hit or not hit_ids:
            continue

        turn_t = abs(wrap_angle(ang - me.angle)) / max(0.5, params.turn_speed)
        kill_bonus = sum(180.0 if effective_hp(enemy_map[tid]) == 1 else 95.0 for tid in hit_ids)
        score = 500.0 + kill_bonus * len(hit_ids) - min_seg * 25.0 - turn_t * 160.0
        if best is None or score > best.score:
            best = ShotSolution(
                angle=ang,
                bounces=min_seg,
                flight_time=params.laser_charge_duration,
                target_id=hit_ids[0],
                score=score,
                is_laser=True,
                is_direct=(min_seg == 0),
            )
    return best

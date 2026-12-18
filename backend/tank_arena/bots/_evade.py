from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Sequence

from tank_arena.sdk import Observation
from tank_arena.sdk.physics import (
    CircleTarget,
    can_bullet_hit_target,
    closest_point_on_segment,
    step_bullet_ccd,
    step_tank_kinematics_inertial,
    trace_laser_beam,
)

from ._nav import Cell, MazeNav, segment_hits_any_wall
from ._params import BotParams, FastWall, wrap_angle


@dataclass(frozen=True)
class PredictedBulletSeg:
    x1: float
    y1: float
    x2: float
    y2: float
    t_start: float
    t_end: float
    bullet_id: str


@dataclass(frozen=True)
class ChargingLaserThreat:
    segments: tuple[tuple[float, float, float, float], ...]
    t_fire: float
    shooter_id: str


@dataclass(frozen=True)
class ThreatField:
    bullet_segs: tuple[PredictedBulletSeg, ...]
    laser_threats: tuple[ChargingLaserThreat, ...]
    immediate_danger: bool
    min_ttc: float


def _closest_point_and_t(
    px: float,
    py: float,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
) -> tuple[float, float, float]:
    abx = x2 - x1
    aby = y2 - y1
    ab_len_sq = abx * abx + aby * aby
    if ab_len_sq <= 1e-9:
        return (x1, y1, 0.0)
    s = ((px - x1) * abx + (py - y1) * aby) / ab_len_sq
    if s < 0.0:
        s = 0.0
    elif s > 1.0:
        s = 1.0
    return (x1 + s * abx, y1 + s * aby, s)


def _rel_segment_min_dist(
    px0: float,
    py0: float,
    px1: float,
    py1: float,
    bx0: float,
    by0: float,
    bx1: float,
    by1: float,
) -> tuple[float, float]:
    """Return (min_dist, s_star in [0, 1]) between two synchronized moving points."""
    rx = px0 - bx0
    ry = py0 - by0
    drx = (px1 - px0) - (bx1 - bx0)
    dry = (py1 - py0) - (by1 - by0)
    denom = drx * drx + dry * dry
    if denom <= 1e-9:
        s = 0.0
    else:
        s = -(rx * drx + ry * dry) / denom
        if s < 0.0:
            s = 0.0
        elif s > 1.0:
            s = 1.0
    cx = rx + s * drx
    cy = ry + s * dry
    return (math.hypot(cx, cy), s)


class ThreatPredictor:
    """Caches multi-bounce bullet predictions and evaluates 9-action safety rollouts."""

    def __init__(self) -> None:
        self._walls_version: int = -1
        self._laser_headings: dict[str, tuple[int, float, int]] = {}
        # bullet_id -> (cached_tick, cached_bounces_left, cached_horizon, raw_segments)
        # raw_segment = (x1, y1, x2, y2, t_start, t_end, bounces_made, base_age, owner_id)
        self._cache: dict[
            str,
            tuple[int, int, float, list[tuple[float, float, float, float, float, float, int, float, str]]],
        ] = {}

    def reset(self) -> None:
        self._cache.clear()
        self._laser_headings.clear()
        self._walls_version = -1

    def build_threat_field(
        self,
        obs: Observation,
        nav: MazeNav,
        params: BotParams,
        *,
        horizon: float = 1.8,
        max_bullet_dist: float = 900.0,
    ) -> ThreatField:
        if nav.walls_version != self._walls_version:
            self._cache.clear()
            self._walls_version = nav.walls_version

        me = obs.self_tank
        tick = obs.match.tick
        dt = params.dt
        walls = nav.compiled_walls
        live_ids: set[str] = set()
        active_segs: list[PredictedBulletSeg] = []
        hit_r = params.bullet_hit_radius
        immediate_danger = False
        min_ttc = 999.0

        # If currently invulnerable (deathmatch respawn), bullets/lasers cannot hurt us
        if me.invuln and me.invuln_timer > 0.25:
            return ThreatField(
                bullet_segs=(),
                laser_threats=(),
                immediate_danger=False,
                min_ttc=999.0,
            )

        local_w = walls

        for b in obs.bullets:
            live_ids.add(b.id)
            b_dist = math.hypot(b.x - me.x, b.y - me.y)
            if b_dist > max_bullet_dist:
                continue

            entry = self._cache.get(b.id)
            need_retrace = True
            if entry is not None:
                c_tick, c_bounces, c_horizon, c_segs = entry
                elapsed = (tick - c_tick) * dt
                if (
                    elapsed >= 0.0
                    and c_bounces == b.bounces_left
                    and (c_horizon - elapsed) >= horizon * 0.65
                ):
                    need_retrace = False
                else:
                    c_segs = []
            else:
                c_tick = tick
                c_segs = []

            if need_retrace:
                rem_life = max(0.05, params.bullet_lifetime - b.age)
                trace_h = min(rem_life, horizon * 1.4)
                speed = math.hypot(b.vx, b.vy)
                if speed <= 1e-3:
                    continue
                res = step_bullet_ccd(
                    b.x,
                    b.y,
                    b.vx,
                    b.vy,
                    b.bounces_left,
                    walls,
                    dt=trace_h,
                    targets=(),
                    bullet_radius=params.bullet_radius,
                    max_substeps=max(2, b.bounces_left + 2),
                )
                pts = res.path_points
                init_bounces = max(0, params.bullet_max_bounces - b.bounces_left)
                c_segs = []
                t_cur = 0.0
                for idx in range(len(pts) - 1):
                    x1, y1 = pts[idx]
                    x2, y2 = pts[idx + 1]
                    seg_len = math.hypot(x2 - x1, y2 - y1)
                    if seg_len <= 1e-5:
                        continue
                    seg_dt = seg_len / speed
                    c_segs.append(
                        (
                            x1,
                            y1,
                            x2,
                            y2,
                            t_cur,
                            t_cur + seg_dt,
                            init_bounces + idx,
                            b.age,
                            b.owner_id,
                        )
                    )
                    t_cur += seg_dt
                c_tick = tick
                self._cache[b.id] = (c_tick, b.bounces_left, trace_h, c_segs)

            elapsed = (tick - c_tick) * dt
            # Project cached segments onto [0, horizon] relative to current tick
            for x1, y1, x2, y2, ts, te, b_made, base_age, owner_id in c_segs:
                if te <= elapsed + 1e-5:
                    continue
                ns = ts - elapsed
                ne = te - elapsed
                if ns >= horizon:
                    break
                sx1, sy1, sx2, sy2 = x1, y1, x2, y2
                if ns < 0.0:
                    frac = -ns / max(1e-6, te - ts)
                    sx1 = x1 + (x2 - x1) * frac
                    sy1 = y1 + (y2 - y1) * frac
                    ns = 0.0
                if ne > horizon:
                    frac = (horizon - ns) / max(1e-6, ne - ns)
                    sx2 = sx1 + (sx2 - sx1) * frac
                    sy2 = sy1 + (sy2 - sy1) * frac
                    ne = horizon

                # Check if bullet can actually hurt us during this segment
                seg_age_end = base_age + elapsed + ne
                if not can_bullet_hit_target(
                    me.id,
                    owner_id,
                    b_made,
                    seg_age_end,
                    params.self_damage_enabled,
                    params.self_damage_grace,
                ):
                    continue

                # Ignore if during deathmatch invuln this segment finishes before invuln ends
                if me.invuln and ne <= me.invuln_timer:
                    continue

                # Quick bounding-box filter relative to me (max tank travel over horizon)
                max_reach = params.forward_speed * min(ne, 0.5) + hit_r + 95.0
                if (
                    max(sx1, sx2) < me.x - max_reach
                    or min(sx1, sx2) > me.x + max_reach
                    or max(sy1, sy2) < me.y - max_reach
                    or min(sy1, sy2) > me.y + max_reach
                ):
                    continue

                seg = PredictedBulletSeg(sx1, sy1, sx2, sy2, ns, ne, b.id)
                active_segs.append(seg)

                # Check immediate danger at our current stationary position
                cx, cy, t_param = _closest_point_and_t(me.x, me.y, sx1, sy1, sx2, sy2)
                d_now = math.hypot(me.x - cx, me.y - cy)
                if d_now < hit_r + 16.0:
                    if not segment_hits_any_wall(me.x, me.y, cx, cy, local_w):
                        t_hit = ns + t_param * (ne - ns)
                        if t_hit < min_ttc:
                            min_ttc = t_hit
                        if t_hit < 0.85 or d_now < hit_r + 8.0:
                            immediate_danger = True

        # Prune expired bullet IDs
        if len(self._cache) > len(live_ids) + 16:
            for bid in list(self._cache.keys()):
                if bid not in live_ids:
                    del self._cache[bid]

        # 对手只公开持有信息。朝向持续不变时，按最早可能的发射时刻规避。
        laser_threats: list[ChargingLaserThreat] = []
        laser_len = params.laser_max_length_cells * nav.cell_size
        for t in obs.tanks:
            if not t.alive or t.id == me.id:
                continue
            if t.team_id is not None and t.team_id == me.team_id:
                continue
            if t.held_item and t.held_item.id == "laser":
                last, angle, streak = self._laser_headings.get(t.id, (-2, 0., 0))
                streak = streak + 1 if last == tick - 1 and abs(angle - t.angle) < 1e-5 else 0
                self._laser_headings[t.id] = (tick, t.angle, streak)
                fire_in = max(dt, params.laser_charge_duration - streak * dt)
                trace = trace_laser_beam(
                    t.x,
                    t.y,
                    t.angle,
                    walls,
                    targets=(),
                    max_length=laser_len,
                    max_bounces=params.laser_max_bounces,
                )
                l_segs = tuple(
                    (trace.points[i][0], trace.points[i][1], trace.points[i + 1][0], trace.points[i + 1][1])
                    for i in range(len(trace.points) - 1)
                )
                # 只为一轮蓄力内可到达的光路启动避让搜索。
                reach = params.tank_radius + 18.0 + params.forward_speed * params.laser_charge_duration
                nearby = False
                for lx1, ly1, lx2, ly2 in l_segs:
                    cx, cy = closest_point_on_segment(me.x, me.y, lx1, ly1, lx2, ly2)
                    distance = math.hypot(me.x - cx, me.y - cy)
                    nearby |= distance < reach
                    if distance < params.tank_radius + 18.0:
                        if not segment_hits_any_wall(me.x, me.y, cx, cy, local_w):
                            immediate_danger = True
                            min_ttc = min(min_ttc, fire_in)
                if nearby:
                    laser_threats.append(ChargingLaserThreat(l_segs, fire_in, t.id))

        return ThreatField(
            bullet_segs=tuple(active_segs),
            laser_threats=tuple(laser_threats),
            immediate_danger=immediate_danger,
            min_ttc=min_ttc,
        )

    def is_stationary_safe(
        self,
        x: float,
        y: float,
        duration: float,
        threat: ThreatField,
        local_walls: Sequence[FastWall],
        params: BotParams,
        margin: float = 6.0,
    ) -> bool:
        """Check whether standing still at (x, y) for `duration` seconds avoids bullets & lasers."""
        hit_r = params.bullet_hit_radius + margin
        for seg in threat.bullet_segs:
            if seg.t_start > duration:
                continue
            # Clip segment to [0, duration]
            sx1, sy1, sx2, sy2 = seg.x1, seg.y1, seg.x2, seg.y2
            if seg.t_end > duration and seg.t_end > seg.t_start + 1e-6:
                frac = (duration - seg.t_start) / (seg.t_end - seg.t_start)
                sx2 = sx1 + (sx2 - sx1) * frac
                sy2 = sy1 + (sy2 - sy1) * frac
            cx, cy = closest_point_on_segment(x, y, sx1, sy1, sx2, sy2)
            if math.hypot(x - cx, y - cy) < hit_r:
                if not segment_hits_any_wall(x, y, cx, cy, local_walls):
                    return False

        laser_r = params.tank_radius + margin
        for lt in threat.laser_threats:
            if lt.t_fire <= duration + 0.05:
                for lx1, ly1, lx2, ly2 in lt.segments:
                    cx, cy = closest_point_on_segment(x, y, lx1, ly1, lx2, ly2)
                    if math.hypot(x - cx, y - cy) < laser_r:
                        if not segment_hits_any_wall(x, y, cx, cy, local_walls):
                            return False
        return True


def evaluate_evasion_actions(
    obs: Observation,
    nav: MazeNav,
    params: BotParams,
    threat: ThreatField,
    *,
    goal_x: float,
    goal_y: float,
    desired_aim_angle: float | None = None,
    aim_weight: float = 22.0,
    rollout_steps: int = 8,
    step_mult: int = 2,
    hazard_cells: set[Cell] | None = None,
    warning_cells: set[Cell] | None = None,
    prefer_degree: bool = False,
    enemy_positions: Sequence[tuple[float, float]] = (),
    ideal_enemy_dist: float | None = None,
) -> tuple[int, int, float]:
    """Evaluate all 9 (move, turn) pairs via kinematics rollout and return (move, turn, best_score)."""
    me = obs.self_tank
    step_dt = params.dt * step_mult
    total_rollout_t = rollout_steps * step_dt
    hit_r = params.bullet_hit_radius
    safe_r = hit_r + 12.0
    warn_r = safe_r + 18.0
    tail_warn_r = safe_r + 16.0

    local_w = nav.compiled_walls
    obstacles = tuple(
        CircleTarget(t.id, t.x, t.y, params.tank_radius)
        for t in obs.tanks
        if t.alive and t.id != me.id and math.hypot(t.x - me.x, t.y - me.y) < params.cell_size * 2.0
    )

    # Pre-filter bullet segments against max possible tank rollout AABB and unpack into flat tuples
    max_reach = params.forward_speed * total_rollout_t + warn_r + 4.0
    box_min_x = me.x - max_reach
    box_max_x = me.x + max_reach
    box_min_y = me.y - max_reach
    box_max_y = me.y + max_reach

    rollout_segs: list[tuple[float, float, float, float, float, float, float]] = []
    tail_segs: list[tuple[float, float, float, float, float, float]] = []
    for seg in threat.bullet_segs:
        sx1, sy1, sx2, sy2 = seg.x1, seg.y1, seg.x2, seg.y2
        s_min_x = sx1 if sx1 < sx2 else sx2
        s_max_x = sx2 if sx1 < sx2 else sx1
        s_min_y = sy1 if sy1 < sy2 else sy2
        s_max_y = sy2 if sy1 < sy2 else sy1
        if s_max_x < box_min_x or s_min_x > box_max_x or s_max_y < box_min_y or s_min_y > box_max_y:
            continue
        ts = seg.t_start
        te = seg.t_end
        if ts < total_rollout_t and te > 0.0:
            inv_span = 1.0 / max(1e-6, te - ts)
            rollout_segs.append((ts, te, inv_span, sx1, sy1, sx2 - sx1, sy2 - sy1))
        if te > total_rollout_t:
            tx1, ty1, tts = sx1, sy1, ts
            if tts < total_rollout_t:
                frac = (total_rollout_t - tts) / max(1e-6, te - tts)
                tx1 = tx1 + (sx2 - tx1) * frac
                ty1 = ty1 + (sy2 - ty1) * frac
                tts = total_rollout_t
            tail_segs.append((tx1, ty1, sx2, sy2, tts, te - tts))

    hz = hazard_cells or set()
    wn = warning_cells or set()
    cur_cell = nav.cell_of(me.x, me.y)
    cur_dist_goal = math.hypot(goal_x - me.x, goal_y - me.y)

    best_action = (0, 0)
    best_score = -1e18
    inv_step_dt = 1.0 / step_dt
    inv_safe_band = 1.0 / max(1.0, safe_r - hit_r)

    for move in (-1, 0, 1):
        for turn in (-1, 0, 1):
            x, y, ang, spd = me.x, me.y, me.angle, me.speed
            score = 0.0
            t_cur = 0.0
            hit_penalty = 0.0

            for _ in range(rollout_steps):
                nx, ny, nang, nspd = step_tank_kinematics_inertial(
                    x,
                    y,
                    ang,
                    spd,
                    move,
                    turn,
                    local_w,
                    nav.arena_width,
                    nav.arena_height,
                    step_dt,
                    tank_radius=params.tank_radius,
                    forward_speed=params.forward_speed,
                    backward_speed=params.backward_speed,
                    acceleration=params.acceleration,
                    deceleration=params.deceleration,
                    turn_speed=params.turn_speed,
                    relaxation_passes=params.wall_slide_iterations,
                    obstacles=obstacles,
                )
                t_next = t_cur + step_dt
                dp_x = nx - x
                dp_y = ny - y

                # Evaluate continuous relative motion against pre-filtered predicted bullets
                for ts, te, inv_span, sx1, sy1, sdx, sdy in rollout_segs:
                    if te <= t_cur or ts >= t_next:
                        continue
                    a = t_cur if t_cur > ts else ts
                    b = t_next if t_next < te else te
                    if b <= a + 1e-6:
                        continue

                    f_p0 = (a - t_cur) * inv_step_dt
                    f_p1 = (b - t_cur) * inv_step_dt
                    px0 = x + dp_x * f_p0
                    py0 = y + dp_y * f_p0
                    px1 = x + dp_x * f_p1
                    py1 = y + dp_y * f_p1

                    f_b0 = (a - ts) * inv_span
                    f_b1 = (b - ts) * inv_span
                    bx0 = sx1 + sdx * f_b0
                    by0 = sy1 + sdy * f_b0
                    bx1 = sx1 + sdx * f_b1
                    by1 = sy1 + sdy * f_b1

                    d_min, s_star = _rel_segment_min_dist(px0, py0, px1, py1, bx0, by0, bx1, by1)
                    if d_min < warn_r:
                        tpx = px0 + (px1 - px0) * s_star
                        tpy = py0 + (py1 - py0) * s_star
                        tbx = bx0 + (bx1 - bx0) * s_star
                        tby = by0 + (by1 - by0) * s_star
                        if not segment_hits_any_wall(tpx, tpy, tbx, tby, local_w):
                            t_hit = a + s_star * (b - a)
                            urgency = 1.0 / (0.18 + t_hit)
                            if d_min <= hit_r + 3.0:
                                hit_penalty += 2600.0 * urgency
                            elif d_min <= safe_r:
                                ratio = (safe_r - d_min) * inv_safe_band
                                hit_penalty += 420.0 * ratio * urgency
                            else:
                                ratio = (warn_r - d_min) / 18.0
                                hit_penalty += 45.0 * ratio * urgency

                # Evaluate enemy charging laser if it fires during this step
                for lt in threat.laser_threats:
                    if t_cur - 0.04 <= lt.t_fire <= t_next + 0.04:
                        for lx1, ly1, lx2, ly2 in lt.segments:
                            cx, cy = closest_point_on_segment(nx, ny, lx1, ly1, lx2, ly2)
                            d_l = math.hypot(nx - cx, ny - cy)
                            if d_l < params.tank_radius + 22.0:
                                if not segment_hits_any_wall(nx, ny, cx, cy, local_w):
                                    if d_l <= params.tank_radius + 4.0:
                                        hit_penalty += 3500.0
                                    else:
                                        hit_penalty += 300.0 * (params.tank_radius + 22.0 - d_l) / 18.0

                x, y, ang, spd = nx, ny, nang, nspd
                t_cur = t_next

            # Post-rollout tail check: penalize stopping in the future path of bullets (t > total_rollout_t)
            for sx1, sy1, sx2, sy2, tts, tspan in tail_segs:
                cx, cy, t_p = _closest_point_and_t(x, y, sx1, sy1, sx2, sy2)
                d_tail = math.hypot(x - cx, y - cy)
                if d_tail < tail_warn_r:
                    if not segment_hits_any_wall(x, y, cx, cy, local_w):
                        t_hit = tts + t_p * tspan
                        urgency = 1.0 / (0.25 + t_hit)
                        if d_tail <= hit_r + 4.0:
                            hit_penalty += 1100.0 * urgency
                        elif d_tail <= safe_r:
                            hit_penalty += 220.0 * ((safe_r - d_tail) / 12.0) * urgency
                        else:
                            hit_penalty += 30.0 * ((tail_warn_r - d_tail) / 16.0) * urgency

            for lt in threat.laser_threats:
                if lt.t_fire > total_rollout_t:
                    for lx1, ly1, lx2, ly2 in lt.segments:
                        cx, cy = closest_point_on_segment(x, y, lx1, ly1, lx2, ly2)
                        d_l = math.hypot(x - cx, y - cy)
                        if d_l < params.tank_radius + 20.0:
                            if not segment_hits_any_wall(x, y, cx, cy, local_w):
                                hit_penalty += 1800.0 if d_l <= params.tank_radius + 5.0 else 220.0

            score -= hit_penalty

            # Hazard / warning cells penalty
            end_cell = nav.cell_of(x, y)
            if end_cell in hz:
                score -= 900.0 if cur_cell not in hz else 220.0
            elif end_cell in wn:
                score -= 220.0 if cur_cell not in wn else 50.0

            # Progress toward goal
            end_dist_goal = math.hypot(goal_x - x, goal_y - y)
            score += (cur_dist_goal - end_dist_goal) * 2.2

            # Bonus for aligning with desired aim angle (allows shooting while dodging!)
            if desired_aim_angle is not None:
                aim_err = abs(wrap_angle(desired_aim_angle - ang))
                score -= aim_err * aim_weight
            else:
                goal_ang = math.atan2(goal_y - y, goal_x - x)
                score -= abs(wrap_angle(goal_ang - ang)) * 8.0

            # Anti-wall-pin / movement freedom bonus
            moved_dist = math.hypot(x - me.x, y - me.y)
            if move != 0 and moved_dist < 4.0:
                score -= 35.0  # Penalize grinding into a wall/tank

            if prefer_degree:
                score += nav.degree.get(end_cell, 1) * 14.0

            if ideal_enemy_dist is not None and enemy_positions:
                min_ed = min(math.hypot(x - ex, y - ey) for ex, ey in enemy_positions)
                if min_ed < params.tank_radius * 3.0:
                    score -= (params.tank_radius * 3.0 - min_ed) * 4.0
                score -= abs(min_ed - ideal_enemy_dist) * 0.15

            if score > best_score:
                best_score = score
                best_action = (move, turn)

    return (best_action[0], best_action[1], best_score)

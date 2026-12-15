from __future__ import annotations

"""Free-For-All (大乱斗) bot for contestant 'gemini-4-neon'.

Architecture:
1. Fast Grid-DDA Spatial Engine & Grid-Aligned Inertial Kinematics (shared.ArenaMap),
   with zero-overhead Manhattan distances on Final Showdown wall dissolution.
2. Deterministic Multi-Bounce Bullet + Charging-Laser Threat Predictor (24-bullet pre-cull,
   12-segment urgent MPC cap, continuous 1.12s lookahead, exact interpolated laser-fire
   escape gradient).
3. Receding-Horizon Inertial Motion Planner (MPC) featuring:
   - Full-speed 150 px/s forward navigation (eliminates slow 100 px/s reverse crawling)
   - Dedicated 2-phase "Sidestep-Then-Snap-Aim" maneuvers to break perpendicular dodge
     paralysis and counter-fire full-speed corridor rushers
   - Optimal 1-HP elastic kiting (240px), active wall-unstick, concave corner-trap
     avoidance, cover-peek ducking, and zero-ammo disengagement
4. Precision Post-Turn Ballistics:
   - Fast-path muzzle check + per-tick self-safety cache + boomerang-proof self-ricochet gate
   - High-rate anti-rusher counter-fire, corridor-span shots, doorway pre-aim, analytical
     1-bounce & 2-bounce bank shots, and fast-DDA-prefiltered multi-bounce laser sniper
   - Shotgun spread safety, double-tap shield breaking, and reactive/proactive/combo shield
5. Adaptive FFA Macro Strategy (2-8 players):
   - Cached weighted Dijkstra tuned for 2*W + 1*K scoring (assertive kill hunting on
     isolated/distracted targets + anti-pinch crossfire avoidance)
   - Exact warning-wave countdown tracking & proactive Final Showdown domination.
"""

import math
from typing import Any

from arena_physics import (
    CircleTarget,
    can_bullet_hit_target,
    can_laser_hit_target,
    cell_center,
    resolve_circle_walls,
    trace_laser_beam,
    trace_muzzle_spawn,
    world_to_cell,
)
from game_params import DEFAULT_PARAMS, GameParams
from shared import (
    ArenaMap,
    BulletTrack,
    RaySegment,
    clamp,
    min_dist_sq_moving_points,
    min_dist_sq_point_segment,
    solve_lead_intercept,
    wrap_angle,
)
from tank_arena_sdk import Action, BaseBot, Observation, TankView

EPS = 1e-9


class LaserThreat:
    __slots__ = ("shooter_id", "fire_time", "segments")

    def __init__(self, shooter_id: str, fire_time: float, segments: list[RaySegment]) -> None:
        self.shooter_id = shooter_id
        self.fire_time = fire_time
        self.segments = segments


class ShotCandidate:
    __slots__ = ("angle", "target_id", "score", "t_flight", "bounces", "is_laser", "is_preaim")

    def __init__(
        self,
        angle: float,
        target_id: str,
        score: float,
        t_flight: float,
        bounces: int,
        is_laser: bool = False,
        is_preaim: bool = False,
    ) -> None:
        self.angle = angle
        self.target_id = target_id
        self.score = score
        self.t_flight = t_flight
        self.bounces = bounces
        self.is_laser = is_laser
        self.is_preaim = is_preaim


class Gemini4NeonFreeForAllBot(BaseBot):
    """Free-For-All (大乱斗) bot for contestant 'gemini-4-neon'."""

    name = "gemini-4-neon"

    def __init__(self) -> None:
        self.params: GameParams = DEFAULT_PARAMS
        self.arena: ArenaMap = ArenaMap()
        self._reset_round_state()

    def _reset_round_state(self) -> None:
        self.enemy_prev: dict[str, tuple[float, float, float, float]] = {}
        self.enemy_vel: dict[str, tuple[float, float]] = {}
        self.seen_bullet_ids: set[str] = set()
        self.enemy_ammo_est: dict[str, int] = {}
        self.enemy_refill_acc: dict[str, float] = {}
        self.enemy_cd_est: dict[str, float] = {}
        self.warn_first_seen: dict[tuple[int, int], float] = {}
        self.time_in_hazard: float = 0.0
        self.last_elapsed: float = -1.0
        self.prev_move: int = 0
        self.prev_turn: int = 0
        self.strafe_dir: int = 1
        self.strafe_switch_t: float = 0.0
        self.burst_idx: int = 0
        self.last_fire_t: float = -10.0
        # Cached safe-zone BFS
        self._safe_cache_key: tuple[int, int, tuple[int, int]] = (-1, -1, (-1, -1))
        self._dist_to_safe: list[int] = []
        self._dist_to_non_hazard: list[int] = []
        self._safe_cells_set: set[int] = set()
        self._hazard_cids: set[int] = set()
        self._warn_cids: set[int] = set()
        # Cached macro navigation path
        self._last_goal_cid: int = -1
        self._last_goal_time: float = -10.0
        self._nav_cache_tick: int = -99
        self._nav_cache_cid: int = -1
        self._nav_cache_pu_count: int = -1
        self._nav_cache_low_ammo: bool = False
        self._cached_nav_path: list[int] = []
        self._cached_pu_xy: tuple[float, float] | None = None
        # Per-tick safety memoization & 2-tick laser sweep cache
        self._safe_angle_cache: dict[int, bool] = {}
        self._laser_cache_tick: int = -99
        self._cached_laser_cand: ShotCandidate | None = None

    def on_round_start(self, map_info: dict[str, Any], config: dict[str, Any]) -> None:
        self.params = GameParams.from_round_config(config)
        self.arena = ArenaMap()
        self._reset_round_state()

    # ------------------------------------------------------------------
    # Main Entry
    # ------------------------------------------------------------------
    def act(self, obs: Observation) -> Action:
        me = obs.self_tank
        if not me.alive:
            return Action()

        mi = obs.map_info
        p = self.params
        elapsed = obs.match.elapsed
        dt_obs = elapsed - self.last_elapsed if self.last_elapsed >= 0.0 else p.dt
        if dt_obs < 0.0 or dt_obs > 1.0:
            self._reset_round_state()
            dt_obs = p.dt
        self.last_elapsed = elapsed
        self._safe_angle_cache.clear()

        # 1. Update dynamic spatial map (zero-APSP on Final Showdown!)
        rebuilt = self.arena.ensure_updated(
            obs.walls, mi.cols, mi.rows, mi.cell_size, open_arena=obs.final_showdown
        )
        if rebuilt:
            self._nav_cache_tick = -99

        # 2. Update hazard/warning tracking & enemy velocity trackers
        my_cell = world_to_cell(me.x, me.y, mi.cols, mi.rows, mi.cell_size)
        my_cid = self.arena.cid(my_cell[0], my_cell[1])
        self._update_hazard_state(obs, my_cell, elapsed, dt_obs)

        enemies = [
            t
            for t in obs.tanks
            if t.alive and (t.team_id is None or t.team_id != me.team_id)
        ]
        self._update_enemy_trackers(enemies, elapsed)
        self._update_enemy_ammo(obs, enemies, dt_obs)

        # Periodically alternate combat weave direction so we never freeze on a static point
        if elapsed - self.strafe_switch_t > 0.95:
            self.strafe_dir = -self.strafe_dir
            self.strafe_switch_t = elapsed

        # Keep tick-0 rebuild frame ultra-fast (<2ms) when spawning safely with no bullets
        if rebuilt and elapsed < 0.05 and not obs.bullets and not obs.hazard_cells:
            sc_x, sc_y = cell_center(obs.safe_center[0], obs.safe_center[1], mi.cell_size)
            diff = wrap_angle(math.atan2(sc_y - me.y, sc_x - me.x) - me.angle)
            turn = 1 if diff > 0.08 else (-1 if diff < -0.08 else 0)
            move = 1 if abs(diff) < 1.1 else 0
            self.prev_move = move
            self.prev_turn = turn
            return Action(move=move, turn=turn)  # type: ignore[arg-type]

        # If currently charging laser, tank cannot move/turn/fire
        if (
            me.active_weapon is not None
            and me.active_weapon.id == "laser"
            and me.active_weapon.charge_timer > 0.0
        ):
            return Action()

        has_shield = any(b.id == "shield" and b.stacks > 0 for b in me.buffs)
        has_shotgun = me.active_weapon is not None and me.active_weapon.id == "shotgun"
        held_id = me.held_item.id if me.held_item is not None else None
        held_rem = me.held_item.remaining_time if me.held_item is not None else 0.0

        bullet_speed = p.bullet_speed * (
            p.ffa_final_showdown_bullet_speed_mult if obs.final_showdown else 1.0
        )

        # 3. Build deterministic bullet & laser threat trajectories
        bullet_tracks, laser_threats = self._build_threats(obs, enemies, me)

        # 4. Strategic macro navigation & target selection (runs first so combat knows primary target)
        nav_target, primary_enemy, urgency_evac, going_for_powerup_dist = self._select_nav_target(
            obs=obs,
            me=me,
            my_cid=my_cid,
            enemies=enemies,
            has_shield=has_shield,
            has_shotgun=has_shotgun,
            held_id=held_id,
            elapsed=elapsed,
        )

        # 5. Evaluate best aim angle + instant laser opportunity + doorway pre-aim
        aim_candidate, laser_now = self._evaluate_aim_and_laser(
            obs=obs,
            me=me,
            my_cid=my_cid,
            enemies=enemies,
            primary_enemy=primary_enemy,
            bullet_tracks=bullet_tracks,
            laser_threats=laser_threats,
            bullet_speed=bullet_speed,
            has_shield=has_shield,
            has_shotgun=has_shotgun,
            held_id=held_id,
            held_rem=held_rem,
        )

        if laser_now:
            self.prev_move = 0
            self.prev_turn = 0
            return Action(move=0, turn=0, fire=False, use_item=True)

        # 6. Receding-Horizon Inertial Motion Planner
        aim_angle = aim_candidate.angle if aim_candidate is not None else None
        aim_priority = aim_candidate.score if aim_candidate is not None else 0.0
        aim_is_laser = aim_candidate.is_laser if aim_candidate is not None else False
        aim_is_preaim = aim_candidate.is_preaim if aim_candidate is not None else False
        move, turn, imminent_unavoidable_hit, _ = self._plan_motion(
            obs=obs,
            me=me,
            my_cid=my_cid,
            enemies=enemies,
            primary_enemy=primary_enemy,
            bullet_tracks=bullet_tracks,
            laser_threats=laser_threats,
            nav_target=nav_target,
            aim_angle=aim_angle,
            aim_priority=aim_priority,
            aim_is_laser=aim_is_laser,
            aim_is_preaim=aim_is_preaim,
            urgency_evac=urgency_evac,
            has_shield=has_shield,
            has_shotgun=has_shotgun,
            held_id=held_id,
            going_for_powerup_dist=going_for_powerup_dist,
        )

        # 7. Exact Post-Turn Fire Decision
        fire_now = False
        if me.ammo > 0 and me.fire_cooldown <= 0.0 and enemies:
            hold_for_laser = (
                aim_candidate is not None
                and aim_candidate.is_laser
                and aim_candidate.score >= 145.0
                and abs(wrap_angle(aim_candidate.angle - me.angle)) < 0.24
                and not has_shotgun
                and min(math.hypot(e.x - me.x, e.y - me.y) for e in enemies) > 165.0
            )
            if not hold_for_laser:
                post_x, post_y, post_ang, post_spd = self.arena.step_tank_fast(
                    me.x,
                    me.y,
                    me.angle,
                    me.speed,
                    move,
                    turn,
                    p.dt,
                    p.tank_radius,
                    p.forward_speed,
                    p.backward_speed,
                    p.acceleration,
                    p.deceleration,
                    p.turn_speed,
                )
                if self._should_fire_at_angle(
                    obs=obs,
                    me=me,
                    angle=post_ang,
                    enemies=enemies,
                    bullet_speed=bullet_speed,
                    has_shotgun=has_shotgun,
                    aim_candidate=aim_candidate,
                ):
                    if self._is_shot_self_safe(
                        post_x, post_y, post_ang, me.id, bullet_speed, has_shotgun, enemies, post_spd
                    ) and (
                        turn == 0
                        or self._is_shot_self_safe(
                            me.x, me.y, me.angle, me.id, bullet_speed, has_shotgun, enemies, me.speed
                        )
                    ):
                        fire_now = True

        # 8. Item activation logic (Shield / Shotgun reactive, proactive, and double-item combo)
        use_item = self._decide_use_item(
            obs=obs,
            me=me,
            enemies=enemies,
            held_id=held_id,
            held_rem=held_rem,
            has_shield=has_shield,
            has_shotgun=has_shotgun,
            imminent_unavoidable_hit=imminent_unavoidable_hit,
            going_for_powerup_dist=going_for_powerup_dist,
        )
        if use_item and held_id == "laser":
            fire_now = False

        if fire_now:
            if obs.match.elapsed - self.last_fire_t > 0.85:
                self.burst_idx = 1
            else:
                self.burst_idx += 1
            self.last_fire_t = obs.match.elapsed

        self.prev_move = move
        self.prev_turn = turn
        return Action(
            move=move,  # type: ignore[arg-type]
            turn=turn,  # type: ignore[arg-type]
            fire=fire_now,
            use_item=use_item,
        )

    # ------------------------------------------------------------------
    # State Tracking (Hazards, Warning Timers, Enemy Motion)
    # ------------------------------------------------------------------
    def _update_hazard_state(
        self,
        obs: Observation,
        my_cell: tuple[int, int],
        elapsed: float,
        dt_obs: float,
    ) -> None:
        arena = self.arena
        haz_list = obs.hazard_cells
        warn_list = obs.warning_cells

        haz_set_xy = set(haz_list)
        if my_cell in haz_set_xy:
            self.time_in_hazard += dt_obs
        else:
            self.time_in_hazard = 0.0

        for cell in warn_list:
            if cell not in self.warn_first_seen:
                self.warn_first_seen[cell] = elapsed
        if self.warn_first_seen:
            warn_set_xy = set(warn_list)
            for c in list(self.warn_first_seen.keys()):
                if c not in warn_set_xy:
                    del self.warn_first_seen[c]

        cache_key = (len(haz_list), len(warn_list), obs.safe_center)
        if cache_key != self._safe_cache_key:
            self._safe_cache_key = cache_key
            self._nav_cache_tick = -99
            cols = arena.cols
            n_cells = cols * arena.rows
            self._hazard_cids = {r * cols + c for (c, r) in haz_list}
            self._warn_cids = {r * cols + c for (c, r) in warn_list}
            danger_cids = self._hazard_cids | self._warn_cids
            safe_sources = [cid for cid in range(n_cells) if cid not in danger_cids]
            if not safe_sources:
                safe_sources = [arena.cid(obs.safe_center[0], obs.safe_center[1])]
            self._safe_cells_set = set(safe_sources)
            self._dist_to_safe, _ = arena.bfs_from_sources(safe_sources, blocked=self._hazard_cids)
            non_haz_sources = [cid for cid in range(n_cells) if cid not in self._hazard_cids]
            if not non_haz_sources:
                non_haz_sources = safe_sources
            self._dist_to_non_hazard, _ = arena.bfs_from_sources(non_haz_sources)

    def _warn_time_left(self, col: int, row: int, elapsed: float) -> float:
        t0 = self.warn_first_seen.get((col, row))
        if t0 is None:
            return self.params.ffa_flood_warning_sec
        return max(0.0, self.params.ffa_flood_warning_sec - (elapsed - t0))

    def _update_enemy_trackers(self, enemies: list[TankView], elapsed: float) -> None:
        alive_ids = set()
        for e in enemies:
            alive_ids.add(e.id)
            e_charging = (
                e.active_weapon is not None
                and e.active_weapon.id == "laser"
                and e.active_weapon.charge_timer > 0.0
            )
            if e_charging:
                self.enemy_vel[e.id] = (0.0, 0.0)
                self.enemy_prev[e.id] = (e.x, e.y, e.angle, elapsed)
                continue
            prev = self.enemy_prev.get(e.id)
            phys_vx = math.cos(e.angle) * e.speed
            phys_vy = math.sin(e.angle) * e.speed
            if prev is not None:
                px, py, _, pt = prev
                dt = elapsed - pt
                if 1e-4 < dt < 0.2:
                    inst_vx = (e.x - px) / dt
                    inst_vy = (e.y - py) / dt
                    # Blend zero-lag physics velocity when enemy is not wall-sliding
                    if (inst_vx - phys_vx) ** 2 + (inst_vy - phys_vy) ** 2 < 1225.0:
                        self.enemy_vel[e.id] = (
                            phys_vx * 0.65 + inst_vx * 0.35,
                            phys_vy * 0.65 + inst_vy * 0.35,
                        )
                    else:
                        old_vx, old_vy = self.enemy_vel.get(e.id, (inst_vx, inst_vy))
                        alpha = 0.72
                        self.enemy_vel[e.id] = (
                            old_vx * (1.0 - alpha) + inst_vx * alpha,
                            old_vy * (1.0 - alpha) + inst_vy * alpha,
                        )
                else:
                    self.enemy_vel[e.id] = (phys_vx, phys_vy)
            else:
                self.enemy_vel[e.id] = (phys_vx, phys_vy)
            self.enemy_prev[e.id] = (e.x, e.y, e.angle, elapsed)

        for eid in list(self.enemy_prev.keys()):
            if eid not in alive_ids:
                del self.enemy_prev[eid]
                self.enemy_vel.pop(eid, None)

    def _update_enemy_ammo(
        self, obs: Observation, enemies: list[TankView], dt_obs: float
    ) -> None:
        """Infer every enemy's live ammo count and fire cooldown from observed bullet spawns."""
        p = self.params
        refill_iv = max(
            0.05,
            p.ammo_refill_interval * (p.ffa_final_showdown_refill_mult if obs.final_showdown else 1.0),
        )
        alive_ids = {e.id for e in enemies}
        for eid in alive_ids:
            if eid not in self.enemy_ammo_est:
                self.enemy_ammo_est[eid] = p.max_ammo
                self.enemy_refill_acc[eid] = 0.0
                self.enemy_cd_est[eid] = 0.0
            else:
                cd = self.enemy_cd_est[eid] - dt_obs
                self.enemy_cd_est[eid] = cd if cd > 0.0 else 0.0
                ammo = self.enemy_ammo_est[eid]
                if ammo < p.max_ammo:
                    acc = self.enemy_refill_acc[eid] + dt_obs
                    while acc >= refill_iv and ammo < p.max_ammo:
                        acc -= refill_iv
                        ammo += 1
                    self.enemy_ammo_est[eid] = ammo
                    self.enemy_refill_acc[eid] = acc if ammo < p.max_ammo else 0.0
                else:
                    self.enemy_refill_acc[eid] = 0.0

        fired_this_tick: set[str] = set()
        current_bids: set[str] = set()
        for b in obs.bullets:
            bid = b.id
            current_bids.add(bid)
            if bid not in self.seen_bullet_ids:
                self.seen_bullet_ids.add(bid)
                if b.age <= 0.10 and b.owner_id in alive_ids:
                    fired_this_tick.add(b.owner_id)
        if len(self.seen_bullet_ids) > 256:
            self.seen_bullet_ids &= current_bids

        for eid in fired_this_tick:
            self.enemy_ammo_est[eid] = max(0, self.enemy_ammo_est.get(eid, p.max_ammo) - 1)
            self.enemy_cd_est[eid] = p.fire_cooldown

        for eid in list(self.enemy_ammo_est.keys()):
            if eid not in alive_ids:
                self.enemy_ammo_est.pop(eid, None)
                self.enemy_refill_acc.pop(eid, None)
                self.enemy_cd_est.pop(eid, None)

    def _predict_enemy_pos(
        self, e: TankView, dt: float, open_arena: bool = False
    ) -> tuple[float, float]:
        if dt <= 0.0:
            return (e.x, e.y)
        if (
            e.active_weapon is not None
            and e.active_weapon.id == "laser"
            and e.active_weapon.charge_timer > 0.0
        ):
            return (e.x, e.y)

        vx, vy = self.enemy_vel.get(e.id, (math.cos(e.angle) * e.speed, math.sin(e.angle) * e.speed))
        if open_arena:
            eff_dt = dt * (0.96 if dt < 0.5 else 0.84)
        else:
            eff_dt = dt * (0.93 if dt < 0.35 else (0.76 if dt < 0.75 else 0.58))
        rad = self.params.tank_radius
        tx = clamp(e.x + vx * eff_dt, rad, self.arena.width - rad)
        ty = clamp(e.y + vy * eff_dt, rad, self.arena.height - rad)
        if self.arena.has_wall_between_points(e.x, e.y, tx, ty):
            cw = self.arena.compiled_walls if self.arena.compiled_walls is not None else self.arena.walls
            return resolve_circle_walls(
                tx, ty, e.x, e.y, rad, cw, self.arena.width, self.arena.height, passes=2
            )
        return (tx, ty)

    # ------------------------------------------------------------------
    # Threat Modeling (Bullets + Charging Lasers)
    # ------------------------------------------------------------------
    def _build_threats(
        self,
        obs: Observation,
        enemies: list[TankView],
        me: Any,
    ) -> tuple[list[BulletTrack], list[LaserThreat]]:
        p = self.params
        arena = self.arena
        horizon = 1.65 if obs.final_showdown else 1.50
        tracks: list[BulletTrack] = []
        mx, my = me.x, me.y

        # Pre-cull distant/expired bullets FIRST before capping at 48 (zero 8P bullet blindness!)
        in_range: list[tuple[float, Any, float]] = []
        for b in obs.bullets:
            rem_life = p.bullet_lifetime - b.age
            if rem_life <= 1e-4:
                continue
            sim_t = rem_life if rem_life < horizon else horizon
            spd = math.hypot(b.vx, b.vy)
            max_reach = spd * sim_t + 175.0
            dx = b.x - mx
            dy = b.y - my
            if abs(dx) > max_reach or abs(dy) > max_reach:
                continue
            in_range.append((dx * dx + dy * dy, b, sim_t))

        if len(in_range) > 48:
            in_range.sort(key=lambda item: item[0])
            in_range = in_range[:48]

        for _, b, sim_t in in_range:
            tr = arena.build_bullet_track(
                bullet_id=b.id,
                owner_id=b.owner_id,
                x=b.x,
                y=b.y,
                vx=b.vx,
                vy=b.vy,
                bounces_left=b.bounces_left,
                age=b.age,
                max_bounces_total=p.bullet_max_bounces,
                bullet_lifetime=p.bullet_lifetime,
                horizon=sim_t,
            )
            if (
                tr.min_x - 150.0 <= mx <= tr.max_x + 150.0
                and tr.min_y - 150.0 <= my <= tr.max_y + 150.0
            ):
                tracks.append(tr)

        laser_threats: list[LaserThreat] = []
        max_laser_len = p.laser_max_length_cells * p.cell_size
        for e in enemies:
            aw = e.active_weapon
            if aw is not None and aw.id == "laser" and aw.charge_timer > 0.0:
                segs = arena.trace_laser_segments(
                    e.x,
                    e.y,
                    e.angle,
                    max_laser_len,
                    p.laser_max_bounces,
                )
                laser_threats.append(
                    LaserThreat(shooter_id=e.id, fire_time=aw.charge_timer, segments=segs)
                )

        return tracks, laser_threats

    # ------------------------------------------------------------------
    # Fast-Path Muzzle + Boomerang-Proof Self-Safety Gate (Cached per Tick)
    # ------------------------------------------------------------------
    def _fast_muzzle(
        self,
        mx: float,
        my: float,
        pang: float,
        bullet_speed: float,
        enemies: list[TankView],
        wc_here: float,
    ) -> tuple[float, float, float, float, int, int, bool, bool]:
        """Returns (sx, sy, vx, vy, bounces_left, bounce_count, instant_hit, destroyed).

        Skips full trace_muzzle_spawn when clear of walls (>23px) and enemies (>44px) — 100% exact!
        """
        p = self.params
        ux = math.cos(pang)
        uy = math.sin(pang)
        near_e = any(abs(e.x - mx) < 46.0 and abs(e.y - my) < 46.0 for e in enemies)
        if wc_here > p.barrel_length + 3.0 and not near_e:
            return (
                mx + ux * p.barrel_length,
                my + uy * p.barrel_length,
                ux * bullet_speed,
                uy * bullet_speed,
                p.bullet_max_bounces,
                0,
                False,
                False,
            )

        local_walls = self.arena.local_walls(mx, my)
        enemy_circles = tuple(
            CircleTarget(e.id, e.x, e.y, p.tank_radius)
            for e in enemies
            if abs(e.x - mx) < 75.0 and abs(e.y - my) < 75.0
        )
        m = trace_muzzle_spawn(
            mx,
            my,
            pang,
            p.barrel_length,
            bullet_speed,
            p.bullet_max_bounces,
            local_walls,
            targets=enemy_circles,
            bullet_radius=p.bullet_radius,
            max_substeps=p.ccd_max_substeps,
        )
        return (
            m.x,
            m.y,
            m.vx,
            m.vy,
            m.bounces_left,
            m.bounce_count,
            m.hit_target_id is not None,
            m.destroyed,
        )

    def _is_shot_self_safe(
        self,
        mx: float,
        my: float,
        angle: float,
        me_id: str,
        bullet_speed: float,
        has_shotgun: bool,
        enemies: list[TankView],
        my_speed: float = 0.0,
    ) -> bool:
        p = self.params
        if not p.self_damage_enabled:
            return True

        cache_key = (
            int(round(mx * 0.5)) * 1000000
            + int(round(my * 0.5)) * 1000
            + int(round((angle % math.tau) * 80.0))
        )
        cached = self._safe_angle_cache.get(cache_key)
        if cached is not None:
            return cached

        arena = self.arena
        if has_shotgun:
            half_spread = math.radians(p.shotgun_spread_angle_deg) * 0.5
            n_p = max(1, p.shotgun_pellet_count)
            if n_p == 1:
                pellet_angles = (angle,)
            else:
                step = (2.0 * half_spread) / (n_p - 1)
                pellet_angles = tuple(angle - half_spread + i * step for i in range(n_p))
        else:
            pellet_angles = (angle,)

        ux_tank, uy_tank = math.cos(angle), math.sin(angle)
        tvx, tvy = ux_tank * my_speed, uy_tank * my_speed
        my_cid = arena.pos_to_cid(mx, my)
        wc, near_sides = arena.wall_clearance_and_walls(mx, my, 24.0)
        cramped = wc < 23.0 or near_sides >= 2 or arena.degree[my_cid] <= 1

        near_r_sq = (p.bullet_hit_radius + 11.5) ** 2
        boom_r_sq = (p.bullet_hit_radius + 8.5) ** 2
        mid_r_sq = (p.bullet_hit_radius + 5.5) ** 2
        enemy_r_sq = (p.bullet_hit_radius - 2.0) ** 2
        inv_spd = 1.0 / max(1.0, bullet_speed)
        cw = arena.compiled_walls if arena.compiled_walls is not None else arena.walls

        for pang in pellet_angles:
            sx, sy, mvx, mvy, b_left, b_cnt, inst_hit, destroyed = self._fast_muzzle(
                mx, my, pang, bullet_speed, enemies, wc
            )
            if inst_hit or destroyed:
                continue
            if b_cnt > 0:
                self._safe_angle_cache[cache_key] = False
                return False

            p_ux = math.cos(pang)
            p_uy = math.sin(pang)
            # Extend horizon to 2.15s to catch delayed 1.6-2.0s corridor boomerangs!
            segs = arena.trace_ray_dda(sx, sy, mvx, mvy, 2.15, b_left)

            t_enemy_absorb = 99.0
            for seg in segs:
                if seg.t0 > 0.65:
                    break
                if seg.bounce_idx > 0:
                    break
                t_mid = (seg.t0 + seg.t1) * 0.5
                for e in enemies:
                    if abs(e.x - seg.x0) > 260.0 and abs(e.x - seg.x1) > 260.0:
                        continue
                    d2e, fe = min_dist_sq_point_segment(e.x, e.y, seg.x0, seg.y0, seg.x1, seg.y1)
                    if d2e < enemy_r_sq:
                        hx = seg.x0 + fe * (seg.x1 - seg.x0)
                        hy = seg.y0 + fe * (seg.y1 - seg.y0)
                        if not arena.has_wall_between_points(e.x, e.y, hx, hy):
                            te = seg.t0 + fe * (seg.t1 - seg.t0)
                            if te < t_enemy_absorb:
                                t_enemy_absorb = te
                    elif t_mid < 0.38:
                        evx, evy = self.enemy_vel.get(e.id, (0.0, 0.0))
                        if evx * evx + evy * evy > 900.0:
                            epx = e.x + evx * t_mid * 0.85
                            epy = e.y + evy * t_mid * 0.85
                            d2p, fp = min_dist_sq_point_segment(epx, epy, seg.x0, seg.y0, seg.x1, seg.y1)
                            if d2p < enemy_r_sq:
                                hx = seg.x0 + fp * (seg.x1 - seg.x0)
                                hy = seg.y0 + fp * (seg.y1 - seg.y0)
                                if not arena.has_wall_between_points(epx, epy, hx, hy):
                                    te = seg.t0 + fp * (seg.t1 - seg.t0)
                                    if te < t_enemy_absorb:
                                        t_enemy_absorb = te

            boom_limit = 2.10 if cramped else 1.80
            mid_limit = 1.60 if cramped else 1.25
            for seg in segs:
                bounces_made = b_cnt + seg.bounce_idx
                if bounces_made == 0 and seg.t1 < p.self_damage_grace:
                    continue

                d2_stat, frac = min_dist_sq_point_segment(mx, my, seg.x0, seg.y0, seg.x1, seg.y1)
                t_at = seg.t0 + frac * (seg.t1 - seg.t0)
                if not can_bullet_hit_target(
                    me_id, me_id, bounces_made, t_at, True, p.self_damage_grace
                ):
                    continue

                is_boomerang = (
                    bounces_made >= 1
                    and ((seg.vx * p_ux + seg.vy * p_uy) * inv_spd) < -0.52
                )

                if t_at <= 0.80:
                    if t_enemy_absorb < 0.38 and t_enemy_absorb < t_at - 0.05:
                        continue
                    if d2_stat < near_r_sq:
                        qx = seg.x0 + frac * (seg.x1 - seg.x0)
                        qy = seg.y0 + frac * (seg.y1 - seg.y0)
                        if not arena.has_wall_between_points(mx, my, qx, qy):
                            self._safe_angle_cache[cache_key] = False
                            return False
                elif is_boomerang and t_at <= boom_limit:
                    if t_enemy_absorb < 0.43 and t_enemy_absorb < t_at - 0.10:
                        continue
                    if d2_stat < boom_r_sq:
                        qx = seg.x0 + frac * (seg.x1 - seg.x0)
                        qy = seg.y0 + frac * (seg.y1 - seg.y0)
                        if not arena.has_wall_between_points(mx, my, qx, qy):
                            self._safe_angle_cache[cache_key] = False
                            return False
                else:
                    if t_enemy_absorb < 0.50 and t_enemy_absorb < t_at - 0.10:
                        continue
                    if t_at <= mid_limit and d2_stat < mid_r_sq:
                        qx = seg.x0 + frac * (seg.x1 - seg.x0)
                        qy = seg.y0 + frac * (seg.y1 - seg.y0)
                        if not arena.has_wall_between_points(mx, my, qx, qy):
                            self._safe_angle_cache[cache_key] = False
                            return False

                # Wall-clamped dynamic self-motion check up to 0.85s (catches driving into wall-bounce!)
                if abs(my_speed) > 5.0 and seg.t0 < 0.85:
                    ov0 = seg.t0
                    ov1 = min(seg.t1, 0.85)
                    if ov1 > ov0:
                        px0 = clamp(mx + tvx * ov0, p.tank_radius, arena.width - p.tank_radius)
                        py0 = clamp(my + tvy * ov0, p.tank_radius, arena.height - p.tank_radius)
                        if arena.has_wall_between_points(mx, my, px0, py0):
                            px0, py0 = resolve_circle_walls(
                                px0, py0, mx, my, p.tank_radius, cw, arena.width, arena.height, passes=2
                            )
                            eff_vx = 0.0
                            eff_vy = 0.0
                        else:
                            px1_t = clamp(mx + tvx * ov1, p.tank_radius, arena.width - p.tank_radius)
                            py1_t = clamp(my + tvy * ov1, p.tank_radius, arena.height - p.tank_radius)
                            if arena.has_wall_between_points(px0, py0, px1_t, py1_t):
                                px1_t, py1_t = resolve_circle_walls(
                                    px1_t, py1_t, px0, py0, p.tank_radius, cw, arena.width, arena.height, passes=2
                                )
                            inv_dov = 1.0 / (ov1 - ov0)
                            eff_vx = (px1_t - px0) * inv_dov
                            eff_vy = (py1_t - py0) * inv_dov
                        bx0 = seg.x0 + seg.vx * (ov0 - seg.t0)
                        by0 = seg.y0 + seg.vy * (ov0 - seg.t0)
                        d2_dyn, tr = min_dist_sq_moving_points(
                            px0, py0, eff_vx, eff_vy, bx0, by0, seg.vx, seg.vy, ov1 - ov0
                        )
                        if d2_dyn < near_r_sq:
                            t_hit = ov0 + tr
                            if t_enemy_absorb < 0.38 and t_enemy_absorb < t_hit - 0.05:
                                continue
                            if can_bullet_hit_target(
                                me_id, me_id, bounces_made, t_hit, True, p.self_damage_grace
                            ):
                                qx = bx0 + seg.vx * tr
                                qy = by0 + seg.vy * tr
                                if not arena.has_wall_between_points(
                                    px0 + eff_vx * tr, py0 + eff_vy * tr, qx, qy
                                ):
                                    self._safe_angle_cache[cache_key] = False
                                    return False

        self._safe_angle_cache[cache_key] = True
        return True

    def _is_freeze_window_safe(
        self,
        me: Any,
        enemies: list[TankView],
        bullet_tracks: list[BulletTrack],
        laser_threats: list[LaserThreat],
        bullet_speed: float,
        has_shield: bool,
        laser_hit_ids: set[str] | None = None,
        allow_shield_absorb_one: bool = False,
    ) -> bool:
        p = self.params
        arena = self.arena
        charge_t = p.laser_charge_duration
        if self.time_in_hazard > 0.0 and (
            self.time_in_hazard + charge_t + 0.12 >= p.ffa_poison_tick_interval - 0.04
        ):
            return False

        mx, my = me.x, me.y
        freeze_hard = charge_t + 0.05
        freeze_soft = charge_t + 0.14
        hard_r = p.bullet_hit_radius + 6.5
        hard_r_sq = hard_r * hard_r
        soft_r = p.bullet_hit_radius + 3.0
        soft_r_sq = soft_r * soft_r
        bbox_r = hard_r + 1.0
        incoming_hits = 0

        for tr in bullet_tracks:
            if not (
                tr.min_x - bbox_r <= mx <= tr.max_x + bbox_r
                and tr.min_y - bbox_r <= my <= tr.max_y + bbox_r
            ):
                continue
            tr_hit = False
            for seg in tr.segments:
                if seg.t0 > freeze_soft:
                    break
                ov1 = min(seg.t1, freeze_soft)
                if ov1 <= seg.t0:
                    continue
                bounces_made = tr.bounces_already + seg.bounce_idx
                dt_seg = ov1 - seg.t0
                x1 = seg.x0 + seg.vx * dt_seg
                y1 = seg.y0 + seg.vy * dt_seg
                d2, frac = min_dist_sq_point_segment(mx, my, seg.x0, seg.y0, x1, y1)
                if d2 < hard_r_sq:
                    t_at = seg.t0 + frac * dt_seg
                    if t_at > freeze_hard and d2 >= soft_r_sq:
                        continue
                    if can_bullet_hit_target(
                        me.id,
                        tr.owner_id,
                        bounces_made,
                        tr.start_age + t_at,
                        p.self_damage_enabled,
                        p.self_damage_grace,
                    ):
                        qx = seg.x0 + frac * (x1 - seg.x0)
                        qy = seg.y0 + frac * (y1 - seg.y0)
                        if not arena.has_wall_between_points(mx, my, qx, qy):
                            tr_hit = True
                            break
            if tr_hit:
                incoming_hits += 1
                if not has_shield or incoming_hits >= 2 or not allow_shield_absorb_one:
                    return False

        laser_r_sq = (p.tank_radius + 5.5) ** 2
        for lt in laser_threats:
            if lt.fire_time <= charge_t + 0.13:
                lt_hit = False
                for seg in lt.segments:
                    d2, frac = min_dist_sq_point_segment(mx, my, seg.x0, seg.y0, seg.x1, seg.y1)
                    if d2 < laser_r_sq:
                        qx = seg.x0 + frac * (seg.x1 - seg.x0)
                        qy = seg.y0 + frac * (seg.y1 - seg.y0)
                        if not arena.has_wall_between_points(mx, my, qx, qy):
                            lt_hit = True
                            break
                if lt_hit:
                    incoming_hits += 1
                    if not has_shield or incoming_hits >= 2 or not allow_shield_absorb_one:
                        return False

        # Unfired close-range enemy counter-shot check (crucial at 0.21s freeze!)
        hit_ids = laser_hit_ids if laser_hit_ids is not None else set()
        inv_tspd = 1.0 / max(0.5, p.turn_speed)
        inv_bspd = 1.0 / max(1.0, bullet_speed)
        max_threat_d = p.barrel_length + p.bullet_hit_radius + bullet_speed * (charge_t + 0.16)
        for e in enemies:
            aw = e.active_weapon
            if aw is not None and aw.id == "laser" and aw.charge_timer > 0.0:
                continue
            ed = math.hypot(e.x - mx, e.y - my)
            if ed > max_threat_d:
                continue
            if arena.has_wall_between_points(mx, my, e.x, e.y):
                continue
            ang_e_to_me = math.atan2(my - e.y, mx - e.x)
            turn_t_e = abs(wrap_angle(ang_e_to_me - e.angle)) * inv_tspd
            e_cd = self.enemy_cd_est.get(e.id, 0.0)
            e_am = self.enemy_ammo_est.get(e.id, p.max_ammo)
            if e_am <= 0:
                refill_rem = max(0.0, p.ammo_refill_interval - self.enemy_refill_acc.get(e.id, 0.0))
                e_cd = max(e_cd, refill_rem)
            bullet_t_e = max(0.0, ed - p.barrel_length - p.bullet_hit_radius) * inv_bspd
            t_arrive = max(turn_t_e, e_cd) + bullet_t_e
            e_is_hit = e.id in hit_ids
            e_has_shield = any(b.id == "shield" and b.stacks > 0 for b in e.buffs)
            if e_is_hit and not e_has_shield:
                # Can interrupt and kill us before our charge finishes!
                if t_arrive <= charge_t + 0.03:
                    incoming_hits += 1
                    if not has_shield or incoming_hits >= 2 or not allow_shield_absorb_one:
                        return False
            else:
                # Non-target crossfire or shielded target who survives our laser
                if t_arrive <= charge_t + 0.14:
                    incoming_hits += 1
                    if not has_shield or incoming_hits >= 2 or not allow_shield_absorb_one:
                        return False

        return True

    def _beam_min_dist(
        self,
        px: float,
        py: float,
        beam_pts: Any,
    ) -> float:
        has_wall = self.arena.has_wall_between_points
        best_d2 = 1e18
        for i in range(len(beam_pts) - 1):
            x0, y0 = beam_pts[i]
            x1, y1 = beam_pts[i + 1]
            d2, frac = min_dist_sq_point_segment(px, py, x0, y0, x1, y1)
            if d2 < best_d2:
                qx = x0 + frac * (x1 - x0)
                qy = y0 + frac * (y1 - y0)
                if not has_wall(px, py, qx, qy):
                    best_d2 = d2
        return math.sqrt(best_d2) if best_d2 < 1e17 else 9999.0

    def _laser_target_escape_dist(
        self,
        e: TankView,
        beam_pts: Any,
        charge_dur: float,
    ) -> float:
        """Exact C++ kinematic upper bound on how far enemy `e` can escape from `beam_pts`."""
        p = self.params
        aw = e.active_weapon
        e_charge = aw.charge_timer if (aw is not None and aw.id == "laser" and aw.charge_timer > 0.0) else 0.0
        # Account for 1-tick reaction delay before opponent sees laser guide line
        t_esc = charge_dur - e_charge - p.dt
        if t_esc <= 0.015:
            return self._beam_min_dist(e.x, e.y, beam_pts)

        start_spd = 0.0 if e_charge > 0.0 else e.speed
        dt_half = t_esc * 0.5
        step_fast = self.arena.step_tank_fast
        rad = p.tank_radius
        f_spd = p.forward_speed
        b_spd = p.backward_speed
        acc = p.acceleration
        dec = p.deceleration
        t_spd = p.turn_speed

        best_d = 0.0
        for mv, tn in ((1, 0), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1)):
            x1, y1, a1, s1 = step_fast(
                e.x, e.y, e.angle, start_spd, mv, tn, dt_half,
                rad, f_spd, b_spd, acc, dec, t_spd
            )
            x2, y2, _, _ = step_fast(
                x1, y1, a1, s1, mv, tn, dt_half,
                rad, f_spd, b_spd, acc, dec, t_spd
            )
            d = self._beam_min_dist(x2, y2, beam_pts)
            if d > best_d:
                best_d = d
        return best_d

    # ------------------------------------------------------------------
    # Combat Solver (Laser Sniper + Direct/Lead + Ricochet + Doorway Pre-Aim)
    # ------------------------------------------------------------------
    def _evaluate_aim_and_laser(
        self,
        obs: Observation,
        me: Any,
        my_cid: int,
        enemies: list[TankView],
        primary_enemy: TankView | None,
        bullet_tracks: list[BulletTrack],
        laser_threats: list[LaserThreat],
        bullet_speed: float,
        has_shield: bool,
        has_shotgun: bool,
        held_id: str | None,
        held_rem: float,
    ) -> tuple[ShotCandidate | None, bool]:
        if not enemies:
            return (None, False)

        best_laser: ShotCandidate | None = None
        if held_id == "laser":
            laser_now, best_laser = self._solve_laser(
                obs, me, my_cid, enemies, bullet_tracks, laser_threats, bullet_speed, has_shield, held_rem
            )
            if laser_now:
                return (best_laser, True)

        best_bullet = self._find_best_bullet_shot(
            obs=obs,
            me=me,
            my_cid=my_cid,
            enemies=enemies,
            bullet_speed=bullet_speed,
            has_shotgun=has_shotgun,
        )

        best_aim = best_bullet
        if best_laser is not None:
            if best_aim is None or best_laser.score > best_aim.score * 0.90:
                best_aim = best_laser

        # Doorway / Corner Pre-Aim: if no direct/ricochet shot yet, pre-aim at the visible
        # junction cell the CLOSEST approaching enemy (maze_dist <= 3) is about to step into!
        if best_aim is None and enemies and not obs.final_showdown:
            closest_e = min(
                enemies,
                key=lambda e: (
                    self.arena.maze_dist(my_cid, self.arena.pos_to_cid(e.x, e.y)),
                    math.hypot(e.x - me.x, e.y - me.y),
                ),
            )
            e_cid = self.arena.pos_to_cid(closest_e.x, closest_e.y)
            md_c = self.arena.maze_dist(my_cid, e_cid)
            if md_c <= 3:
                for nb in self.arena.neighbors[e_cid]:
                    if self.arena.maze_dist(my_cid, nb) < md_c:
                        nx, ny = self.arena.cid_center(nb)
                        if not self.arena.has_wall_between_points(me.x, me.y, nx, ny):
                            best_aim = ShotCandidate(
                                angle=math.atan2(ny - me.y, nx - me.x),
                                target_id=closest_e.id,
                                score=85.0 if md_c <= 2 else 48.0,
                                t_flight=0.5,
                                bounces=0,
                                is_preaim=True,
                            )
                            break

        return (best_aim, False)

    def _solve_laser(
        self,
        obs: Observation,
        me: Any,
        my_cid: int,
        enemies: list[TankView],
        bullet_tracks: list[BulletTrack],
        laser_threats: list[LaserThreat],
        bullet_speed: float,
        has_shield: bool,
        held_rem: float,
    ) -> tuple[bool, ShotCandidate | None]:
        p = self.params
        arena = self.arena
        mx, my, mang = me.x, me.y, me.angle
        charge_t = p.laser_charge_duration
        max_len = p.laser_max_length_cells * p.cell_size
        max_b = p.laser_max_bounces
        open_ar = obs.final_showdown
        cw = arena.compiled_walls if arena.compiled_walls is not None else obs.walls
        rad = p.tank_radius

        sorted_enemies = sorted(
            enemies,
            key=lambda e: (
                arena.maze_dist(my_cid, arena.pos_to_cid(e.x, e.y)),
                math.hypot(e.x - mx, e.y - my),
            ),
        )
        pred_targets: list[tuple[TankView, float, float, bool]] = []
        enemy_info: dict[
            str, tuple[TankView, float, float, bool, float, float, float, float, bool, bool, bool]
        ] = {}
        inv_tspd = 1.0 / max(0.1, p.turn_speed)
        inv_bspd = 1.0 / max(1.0, bullet_speed)
        for e in sorted_enemies:
            px, py = self._predict_enemy_pos(e, charge_t * 0.80, open_ar)
            e_shield = any(b.id == "shield" and b.stacks > 0 for b in e.buffs)
            pred_targets.append((e, px, py, e_shield))
            evx, evy = self.enemy_vel.get(e.id, (0.0, 0.0))
            aw = e.active_weapon
            e_chg_long = (
                aw is not None
                and aw.id == "laser"
                and aw.charge_timer >= max(0.08, charge_t - 0.11)
            )
            ecid = arena.pos_to_cid(e.x, e.y)
            _, e_sides = arena.wall_clearance_and_walls(e.x, e.y, 26.0)
            e_trapped = arena.degree[ecid] <= 1 or e_sides >= 2
            ed = math.hypot(e.x - mx, e.y - my)
            e_close_danger = False
            if not has_shield and ed < p.barrel_length + p.bullet_hit_radius + bullet_speed * (charge_t + 0.08):
                if not arena.has_wall_between_points(mx, my, e.x, e.y):
                    ang_e_to_me = math.atan2(my - e.y, mx - e.x)
                    t_arr = (
                        abs(wrap_angle(ang_e_to_me - e.angle)) * inv_tspd
                        + max(0.0, ed - p.barrel_length - p.bullet_hit_radius) * inv_bspd
                    )
                    if t_arr <= charge_t + 0.05:
                        e_close_danger = True
            enemy_info[e.id] = (
                e,
                px,
                py,
                e_shield,
                math.cos(e.angle),
                math.sin(e.angle),
                evx,
                evy,
                e_chg_long,
                e_trapped,
                e_close_danger,
            )

        # 1. Exact C++ immediate-fire check at current barrel angle with kinematic escapability gate
        fire_targets = [CircleTarget(me.id, mx, my, rad + 2.5)]
        for e, px, py, _ in pred_targets:
            fire_targets.append(CircleTarget(e.id, px, py, rad - 1.8))
        res = trace_laser_beam(
            mx, my, mang, cw, fire_targets, max_length=max_len, max_bounces=max_b
        )
        self_hit = any(
            h.target_id == me.id
            and can_laser_hit_target(me.id, me.id, h.segment_index, p.self_damage_enabled)
            for h in res.hits
        )
        if not self_hit:
            enemy_hits = [h for h in res.hits if h.target_id != me.id]
            if enemy_hits:
                # Verify angular self-safety margin (+/- 0.018 rad) in C++ (~4 us)
                self_guard = (CircleTarget(me.id, mx, my, rad + 4.0),)
                safe_margin = True
                for d_ang in (-0.018, 0.018):
                    rm = trace_laser_beam(
                        mx, my, mang + d_ang, cw, self_guard, max_length=max_len, max_bounces=max_b
                    )
                    if any(
                        can_laser_hit_target(me.id, me.id, h.segment_index, p.self_damage_enabled)
                        for h in rm.hits
                    ):
                        safe_margin = False
                        break
                if safe_margin:
                    hit_eids: set[str] = set()
                    unsh_cnt = 0
                    min_esc_unsh = 9999.0
                    min_esc_any = 9999.0
                    best_unsh_center = 9999.0
                    best_any_center = 9999.0
                    best_unsh_bounces = 0
                    for h in enemy_hits:
                        tid = h.target_id
                        if tid in hit_eids or tid not in enemy_info:
                            continue
                        hit_eids.add(tid)
                        e_obj, px_e, py_e, e_sh, *_ = enemy_info[tid]
                        esc_d = self._laser_target_escape_dist(e_obj, res.points, charge_t)
                        pred_d = self._beam_min_dist(px_e, py_e, res.points)
                        now_d = self._beam_min_dist(e_obj.x, e_obj.y, res.points)
                        cen_d = pred_d if pred_d < now_d else now_d
                        if esc_d < min_esc_any:
                            min_esc_any = esc_d
                        if cen_d < best_any_center:
                            best_any_center = cen_d
                        if not e_sh:
                            unsh_cnt += 1
                            if esc_d < min_esc_unsh:
                                min_esc_unsh = esc_d
                                best_unsh_center = cen_d
                                best_unsh_bounces = h.segment_index

                    # Tiered fire-worthiness gate calibrated for charge_duration (e.g. 0.21s):
                    # Tier 1: Checkmate / near-unescapable / multi-kill -> fire aggressively
                    tier1 = (
                        (unsh_cnt >= 2 and best_unsh_center <= rad - 2.0)
                        or (unsh_cnt >= 1 and min_esc_unsh <= rad + 2.5 and best_unsh_center <= rad - 2.5)
                    )
                    # Tier 2: Dead-center shot on constrained/cover/expiring/low-ammo target
                    tier2 = (
                        unsh_cnt >= 1
                        and best_unsh_center <= rad - 4.0
                        and (
                            min_esc_unsh <= rad + 6.5
                            or (best_unsh_bounces >= 1 and min_esc_unsh <= rad + 10.5)
                            or ((held_rem < 8.5 or me.ammo <= 1 or open_ar) and min_esc_unsh <= rad + 11.5)
                        )
                    )
                    # Tier 3: Expiring laser or zero-ammo shield pop
                    tier3 = (
                        (held_rem < 2.5 and best_any_center <= rad - 2.0)
                        or (
                            (held_rem < 4.5 or me.ammo == 0)
                            and min_esc_any <= rad + 5.0
                            and best_any_center <= rad - 3.5
                        )
                    )
                    if tier1 or tier2 or tier3:
                        if self._is_freeze_window_safe(
                            me=me,
                            enemies=enemies,
                            bullet_tracks=bullet_tracks,
                            laser_threats=laser_threats,
                            bullet_speed=bullet_speed,
                            has_shield=has_shield,
                            laser_hit_ids=hit_eids,
                            allow_shield_absorb_one=tier1,
                        ):
                            return (
                                True,
                                ShotCandidate(
                                    mang,
                                    enemy_hits[0].target_id,
                                    320.0 if tier1 else 260.0,
                                    charge_t,
                                    enemy_hits[0].segment_index,
                                    is_laser=True,
                                ),
                            )

        # 2. High-res native C++17 360-deg + analytical 1-bounce laser sniper search (~0.13ms)
        tick = obs.match.tick
        prev_laser_ang = (
            self._cached_laser_cand.angle
            if (self._cached_laser_cand is not None and tick - self._laser_cache_tick <= 3)
            else None
        )
        cand_angles: list[float] = []
        if prev_laser_ang is not None:
            cand_angles.append(prev_laser_ang)
        for idx, (e, px, py, _) in enumerate(pred_targets):
            cand_angles.append(math.atan2(py - my, px - mx))
            if idx < 3:
                cand_angles.extend(self._mirror_angles_1bounce(mx, my, px, py, max_cells=3))

        # 48 uniform angles (7.5 deg step) with 2-tick half-step phase -> effective 3.75 deg coverage!
        phase = (tick % 2) * (math.tau / 96.0)
        step_ang = math.tau / 48.0
        for i in range(48):
            cand_angles.append(phase + i * step_ang)

        search_targets = [CircleTarget(me.id, mx, my, rad + 4.5)]
        for e, px, py, _ in pred_targets:
            search_targets.append(CircleTarget(e.id, px, py, rad - 1.5))
        search_targets_t = tuple(search_targets)

        best_cand: ShotCandidate | None = None
        sd_on = p.self_damage_enabled
        # Scale perpendicular dodge penalty smoothly with charge_duration
        perp_pen_scale = clamp((charge_t - 0.12) / 0.12, 0.35, 0.80)

        def _score_beam_hits(res_obj: Any, ang_val: float, include_center: bool) -> tuple[float, str, int]:
            if not res_obj.hits:
                return (0.0, "", 99)
            pts = res_obj.points
            n_pts = len(pts)
            self_bad = False
            hit_score = 0.0
            first_tid = ""
            best_b = 99
            seen_tids: set[str] = set()
            for h in res_obj.hits:
                tid = h.target_id
                if tid == me.id:
                    if can_laser_hit_target(me.id, me.id, h.segment_index, sd_on):
                        self_bad = True
                        break
                    continue
                if tid in seen_tids or tid not in enemy_info:
                    continue
                seen_tids.add(tid)
                e_obj, px_e, py_e, e_sh, ecos, esin, evx, evy, e_chg_long, e_trapped, e_close_danger = (
                    enemy_info[tid]
                )
                si = h.segment_index
                if 0 <= si < n_pts - 1:
                    sdx = pts[si + 1][0] - pts[si][0]
                    sdy = pts[si + 1][1] - pts[si][1]
                    slen = math.hypot(sdx, sdy)
                    if slen > 1e-6:
                        bux = sdx / slen
                        buy = sdy / slen
                    else:
                        bux, buy = math.cos(ang_val), math.sin(ang_val)
                else:
                    bux, buy = math.cos(ang_val), math.sin(ang_val)

                if e_chg_long:
                    align_mult = 1.45
                else:
                    # sin_rel = 0 (parallel/corridor-aligned -> unescapable) vs 1 (perpendicular -> dodgeable)
                    sin_rel = abs(ecos * buy - esin * bux)
                    align_mult = 1.32 - perp_pen_scale * sin_rel
                    v_perp = abs(evx * buy - evy * bux)
                    if v_perp > 85.0:
                        align_mult *= 0.72
                    if e_trapped:
                        align_mult *= 1.25
                if si >= 1 and arena.has_wall_between_points(mx, my, e_obj.x, e_obj.y):
                    align_mult *= 1.15
                if si == 0 and e_close_danger:
                    align_mult *= 0.38

                base_v = 80.0 if e_sh else 205.0
                val = (base_v * align_mult) / (1.0 + 0.08 * si)
                if include_center:
                    d_cen = self._beam_min_dist(px_e, py_e, pts)
                    val += max(0.0, rad - d_cen) * 3.8
                hit_score += val
                if not first_tid:
                    first_tid = tid
                if si < best_b:
                    best_b = si
            if self_bad or hit_score <= 0.0:
                return (0.0, "", 99)
            return (hit_score, first_tid, best_b)

        for ang in cand_angles:
            res = trace_laser_beam(
                mx, my, ang, cw, search_targets_t, max_length=max_len, max_bounces=max_b
            )
            hit_score, first_tid, best_b = _score_beam_hits(res, ang, False)
            if hit_score <= 0.0:
                continue
            ang_err = abs(wrap_angle(ang - mang))
            turn_t = ang_err * inv_tspd
            total = hit_score / (1.0 + 1.05 * turn_t)
            if prev_laser_ang is not None and abs(wrap_angle(ang - prev_laser_ang)) < 0.08:
                total += 14.0
            if best_cand is None or total > best_cand.score:
                best_cand = ShotCandidate(
                    angle=ang,
                    target_id=first_tid,
                    score=total,
                    t_flight=charge_t,
                    bounces=best_b,
                    is_laser=True,
                )

        # 3. Local dead-center refinement (+/- 0.042 rad): aim through target core, NEVER edge-graze!
        if best_cand is not None:
            base_ang = best_cand.angle
            best_ref_cand: ShotCandidate | None = None
            best_ref_pts: Any = None
            best_ref_score = -1.0
            for d_ang in (-0.042, -0.028, -0.014, 0.0, 0.014, 0.028, 0.042):
                ang = (base_ang + d_ang) % math.tau
                res = trace_laser_beam(
                    mx, my, ang, cw, search_targets_t, max_length=max_len, max_bounces=max_b
                )
                hit_score, first_tid, best_b = _score_beam_hits(res, ang, True)
                if hit_score <= 0.0:
                    continue
                ang_err = abs(wrap_angle(ang - mang))
                # Gentle turn tiebreaker so centering dominates over near-edge bias
                ref_score = hit_score / (1.0 + 0.55 * (ang_err * inv_tspd))
                if ref_score > best_ref_score:
                    best_ref_score = ref_score
                    best_ref_pts = res.points
                    best_ref_cand = ShotCandidate(
                        angle=ang,
                        target_id=first_tid,
                        score=hit_score / (1.0 + 1.05 * (ang_err * inv_tspd)),
                        t_flight=charge_t,
                        bounces=best_b,
                        is_laser=True,
                    )
            if best_ref_cand is not None:
                best_cand = best_ref_cand
                # Final kinematic calibration on winning laser candidate (~3.6 us)
                if best_ref_pts is not None and best_cand.target_id in enemy_info:
                    e_obj = enemy_info[best_cand.target_id][0]
                    esc_d = self._laser_target_escape_dist(e_obj, best_ref_pts, charge_t)
                    if esc_d <= rad + 2.5:
                        best_cand.score *= 1.25
                    elif esc_d > rad + 10.0 and held_rem >= 6.0:
                        best_cand.score *= 0.52

        self._laser_cache_tick = tick
        self._cached_laser_cand = best_cand
        return (False, best_cand)

    def _should_fire_at_angle(
        self,
        obs: Observation,
        me: Any,
        angle: float,
        enemies: list[TankView],
        bullet_speed: float,
        has_shotgun: bool,
        aim_candidate: ShotCandidate | None = None,
    ) -> bool:
        p = self.params
        arena = self.arena
        mx, my = me.x, me.y
        open_ar = obs.final_showdown

        if not self._is_shot_self_safe(
            mx, my, angle, me.id, bullet_speed, has_shotgun, enemies, me.speed
        ):
            return False

        # Own-Bullet Self-Flood Guard: prevents building 6-9 bullet self-ricochet cages in enclosed rooms!
        # Never restricts point-blank kill duels (<=135px normal, <=105px shotgun) or shielded brawls.
        if not open_ar:
            has_sh_self = any(b.id == "shield" and b.stacks > 0 for b in me.buffs)
            if not has_sh_self:
                own_near = sum(
                    1
                    for b in obs.bullets
                    if b.owner_id == me.id and abs(b.x - mx) < 400.0 and abs(b.y - my) < 400.0
                )
                if own_near >= 4:
                    min_ed_near = min((math.hypot(e.x - mx, e.y - my) for e in enemies), default=999.0)
                    if has_shotgun:
                        if (own_near >= 4 and min_ed_near > 140.0) or (own_near >= 6 and min_ed_near > 105.0):
                            return False
                    else:
                        if own_near >= 5 and min_ed_near > 135.0:
                            return False

        # Fast-path guaranteed execution for verified close/kill-zone direct & 3-shot fan shots
        if (
            aim_candidate is not None
            and not aim_candidate.is_laser
            and not aim_candidate.is_preaim
            and aim_candidate.bounces == 0
            and aim_candidate.t_flight <= (0.48 if has_shotgun else 0.68)
            and (me.ammo >= 2 or aim_candidate.t_flight <= 0.45)
        ):
            tol = 0.125 if aim_candidate.t_flight <= 0.42 else 0.10
            if abs(wrap_angle(aim_candidate.angle - angle)) < tol:
                check_d = min(44.0, max(p.barrel_length + 4.0, aim_candidate.t_flight * bullet_speed * 0.55))
                if not arena.has_wall_between_points(
                    mx, my, mx + math.cos(angle) * check_d, my + math.sin(angle) * check_d
                ):
                    return True

        if has_shotgun:
            half_spread = math.radians(p.shotgun_spread_angle_deg) * 0.5
            pellet_angles = (angle - half_spread, angle, angle + half_spread)
        else:
            pellet_angles = (angle,)

        wc_here = arena.wall_clearance(mx, my)
        best_direct_q = 0.0
        best_rico_q = 0.0
        direct_has_shield = False
        direct_rushing = False
        direct_ed = 9999.0
        direct_d_hit = 999.0
        direct_t_hit = 9.0
        direct_laser_charging = False
        rico_has_shield = False
        rico_t_hit = 9.0
        rico_quick_clean = False
        max_flight = 1.60 if open_ar else 1.45

        # Check if we already have a fresh own-bullet converging on an enemy (for Pincer Follow-Up!)
        own_fresh_bullets = [
            b for b in obs.bullets if b.owner_id == me.id and b.age < 0.38
        ] if me.ammo >= 3 else []

        for pang in pellet_angles:
            sx, sy, mvx, mvy, b_left, _, inst_hit, destroyed = self._fast_muzzle(
                mx, my, pang, bullet_speed, enemies, wc_here
            )
            if inst_hit:
                return True
            if destroyed:
                continue

            segs = arena.trace_ray_dda(sx, sy, mvx, mvy, max_flight, min(3, b_left))
            for seg in segs:
                if seg.bounce_idx > 2 and not open_ar:
                    break
                dt_seg = seg.t1 - seg.t0
                if dt_seg <= 1e-6:
                    continue
                for e in enemies:
                    evx, evy = self.enemy_vel.get(e.id, (0.0, 0.0))
                    epx0, epy0 = self._predict_enemy_pos(e, seg.t0, open_ar)
                    damp = (0.94 if open_ar else 0.88) if seg.t0 < 0.45 else (0.80 if open_ar else 0.62)
                    d2_mov, tr = min_dist_sq_moving_points(
                        epx0,
                        epy0,
                        evx * damp,
                        evy * damp,
                        seg.x0,
                        seg.y0,
                        seg.vx,
                        seg.vy,
                        dt_seg,
                    )
                    d2_sta, frac_s = min_dist_sq_point_segment(
                        e.x, e.y, seg.x0, seg.y0, seg.x1, seg.y1
                    )

                    hit_r = p.bullet_hit_radius - 0.5  # 17.5 px
                    # Allow pincer bracket follow-up when a fresh own-bullet is already forcing a dodge!
                    pincer_active = False
                    if seg.bounce_idx == 0 and own_fresh_bullets and seg.t0 < 0.01:
                        ed_now = math.hypot(e.x - mx, e.y - my)
                        if 75.0 < ed_now < 270.0:
                            ang_to_e = math.atan2(e.y - my, e.x - mx)
                            for ob in own_fresh_bullets:
                                ob_ang = math.atan2(ob.vy, ob.vx)
                                if abs(wrap_angle(ob_ang - ang_to_e)) < 0.16:
                                    if 0.05 < abs(wrap_angle(pang - ob_ang)) < 0.24:
                                        pincer_active = True
                                        break
                    near_r = p.bullet_hit_radius + (21.0 if pincer_active else (8.5 if me.ammo >= 5 else 6.0))

                    d2_min = d2_mov if d2_mov <= d2_sta else d2_sta
                    if d2_min > near_r * near_r:
                        continue

                    d_hit = math.sqrt(d2_min)
                    if d2_mov <= d2_sta:
                        hx = seg.x0 + seg.vx * tr
                        hy = seg.y0 + seg.vy * tr
                        tx = epx0 + evx * damp * tr
                        ty = epy0 + evy * damp * tr
                        t_hit = seg.t0 + tr
                    else:
                        hx = seg.x0 + frac_s * (seg.x1 - seg.x0)
                        hy = seg.y0 + frac_s * (seg.y1 - seg.y0)
                        tx, ty = e.x, e.y
                        t_hit = seg.t0 + frac_s * dt_seg

                    if arena.has_wall_between_points(tx, ty, hx, hy):
                        continue

                    if d_hit <= hit_r:
                        q = 1.0
                    else:
                        q = max(0.0, 1.0 - (d_hit - hit_r) / (near_r - hit_r)) * 0.62

                    q /= 1.0 + 0.65 * t_hit + 0.28 * seg.bounce_idx
                    if (
                        seg.bounce_idx == 1
                        and d_hit <= hit_r
                        and me.ammo >= 4
                        and arena.has_wall_between_points(mx, my, e.x, e.y)
                    ):
                        q *= 1.18
                    if has_shotgun:
                        q *= 1.40
                    if open_ar:
                        q *= 1.35
                    e_charging = (
                        e.active_weapon is not None
                        and e.active_weapon.id == "laser"
                        and e.active_weapon.charge_timer > 0
                    )
                    if e_charging:
                        q *= 1.75

                    e_sh = any(b.id == "shield" and b.stacks > 0 for b in e.buffs)
                    if seg.bounce_idx == 0:
                        if q > best_direct_q:
                            best_direct_q = q
                            direct_has_shield = e_sh
                            direct_d_hit = d_hit
                            direct_t_hit = t_hit
                            direct_laser_charging = e_charging
                            ed = max(1.0, math.hypot(mx - e.x, my - e.y))
                            direct_ed = ed
                            closing = (evx * (mx - e.x) + evy * (my - e.y)) / ed
                            direct_rushing = closing > 55.0 and ed < 340.0
                    else:
                        if q > best_rico_q:
                            best_rico_q = q
                            rico_has_shield = e_sh
                            rico_t_hit = t_hit
                            rico_quick_clean = d_hit <= hit_r - 2.0 and t_hit < 0.58

        # 1. Direct LOS shot evaluation:
        #    Astra-grade ammo discipline: NEVER waste ammo below 4-5 at >230px;
        #    UNLOAD AT FULL 5 shots/sec INSIDE KILL ZONE (<225px or vs rushers)!
        hit_r_core = p.bullet_hit_radius - 1.5
        if best_direct_q > 0.0:
            if has_shotgun:
                d_thresh = 0.20 if me.ammo >= 2 else 0.34
                if best_direct_q >= d_thresh:
                    return True
            elif open_ar or direct_laser_charging:
                d_thresh = 0.22 if me.ammo >= 2 else 0.36
                if best_direct_q >= d_thresh:
                    return True
            elif direct_ed <= 195.0 or direct_rushing:
                # KILL ZONE / ANTI-RUSHER FULL-AUTO BLITZ!
                if direct_ed <= 150.0:
                    d_thresh = 0.20 if me.ammo >= 2 else 0.28
                else:
                    d_thresh = 0.23 if me.ammo >= 2 else 0.32
                if direct_rushing:
                    d_thresh *= 0.85
                if best_direct_q >= d_thresh:
                    return True
            elif direct_ed <= 255.0:
                # CLOSE-MID PRESSURE ZONE: engage freely down to 3 reserve ammo (no 226px firing cliff!)
                if me.ammo >= 4:
                    d_thresh = 0.24
                elif me.ammo == 3:
                    d_thresh = 0.30
                else:
                    d_thresh = 9.9
                if best_direct_q >= d_thresh:
                    return True
            elif direct_ed <= 330.0 and direct_t_hit <= 0.95:
                # MID-RANGE: preserve 4-5 bullets in reserve for close-quarters execution!
                if me.ammo >= 6:
                    d_thresh = 0.28
                elif me.ammo == 5:
                    d_thresh = 0.42
                elif me.ammo == 4 and direct_d_hit <= hit_r_core:
                    d_thresh = 0.54
                else:
                    d_thresh = 9.9
                if direct_has_shield and me.ammo >= 6:
                    d_thresh *= 0.90
                if best_direct_q >= d_thresh:
                    return True
            else:
                # LONG-RANGE (>330px): ONLY fire when clip is full (ammo==7) & dead-center!
                if me.ammo >= 7 and direct_d_hit <= hit_r_core and best_direct_q >= 0.34:
                    return True

        # 2. Ricochet shot evaluation: NEVER drain below 4 ammo on speculative wall bounces!
        if best_rico_q > 0.0:
            if has_shotgun:
                r_thresh = 0.28 if me.ammo >= 3 else 0.44
                if best_rico_q >= r_thresh:
                    return True
            elif open_ar:
                r_thresh = 0.34 if me.ammo >= 3 else 0.52
                if best_rico_q >= r_thresh:
                    return True
            else:
                # Own-Ricochet Flood Guard: in crowded rooms, don't clutter own escape space with >3 own bounces
                has_sh_self = any(b.id == "shield" and b.stacks > 0 for b in me.buffs)
                if not has_sh_self and not rico_quick_clean:
                    own_near_r = sum(
                        1
                        for b in obs.bullets
                        if b.owner_id == me.id and abs(b.x - mx) < 380.0 and abs(b.y - my) < 380.0
                    )
                    if own_near_r >= 4:
                        return False
                if me.ammo >= 6 and rico_t_hit <= 0.95:
                    r_thresh = 0.30
                elif me.ammo == 5 and rico_t_hit <= 0.85:
                    r_thresh = 0.38
                elif me.ammo == 4 and rico_quick_clean:
                    r_thresh = 0.50
                else:
                    return False
                if rico_has_shield and me.ammo >= 6:
                    r_thresh *= 0.92
                if best_rico_q >= r_thresh:
                    return True

        return False

    def _find_best_bullet_shot(
        self,
        obs: Observation,
        me: Any,
        my_cid: int,
        enemies: list[TankView],
        bullet_speed: float,
        has_shotgun: bool,
    ) -> ShotCandidate | None:
        p = self.params
        arena = self.arena
        mx, my, mang = me.x, me.y, me.angle
        open_ar = obs.final_showdown

        ranked = sorted(
            enemies,
            key=lambda e: (
                arena.maze_dist(my_cid, arena.pos_to_cid(e.x, e.y)),
                math.hypot(e.x - mx, e.y - my),
            ),
        )[:3]

        best: ShotCandidate | None = None
        fallback_close_aim: ShotCandidate | None = None
        fallback_close_d = 9999.0
        burst_phase = (
            (self.burst_idx % 3)
            if (obs.match.elapsed - self.last_fire_t <= 0.75 and me.ammo >= 2)
            else 0
        )

        for idx, e in enumerate(ranked):
            dist_euclid = math.hypot(e.x - mx, e.y - my)
            mdist = arena.maze_dist(my_cid, arena.pos_to_cid(e.x, e.y))
            if mdist > 8 and not open_ar:
                continue

            evx, evy = self.enemy_vel.get(e.id, (0.0, 0.0))
            e_shield = any(b.id == "shield" and b.stacks > 0 for b in e.buffs)
            closing = (evx * (mx - e.x) + evy * (my - e.y)) / max(1.0, dist_euclid)
            priority = 1.0
            if e_shield:
                priority *= 0.82 if not has_shotgun else 1.15
            if self.enemy_ammo_est.get(e.id, p.max_ammo) <= 0:
                priority *= 1.22
            if closing > 45.0 and dist_euclid < 360.0:
                priority *= 1.45
            if (
                e.active_weapon is not None
                and e.active_weapon.id == "laser"
                and e.active_weapon.charge_timer > 0
            ):
                priority *= 2.45 if dist_euclid < 155.0 else 2.05
            priority *= 1.0 + 230.0 / (dist_euclid + 95.0)

            cand_list: list[float] = []
            lead_ang: float | None = None
            lead_damp = 0.96 if open_ar else 0.88
            lead = solve_lead_intercept(
                mx, my, e.x, e.y, evx * lead_damp, evy * lead_damp, bullet_speed, max_t=1.45
            )
            if lead is not None:
                _, _, lt_raw = lead
                # Exact muzzle-spawn & hit-radius offset (fixes 9-17px close-range over-lead!)
                muzzle_off = p.barrel_length + 0.30 * p.bullet_hit_radius
                inv_bs = 1.0 / max(1.0, bullet_speed)
                lt = max(0.0, lt_raw - muzzle_off * inv_bs)
                px_i, py_i = self._predict_enemy_pos(e, lt, open_ar)
                lt = max(0.0, (math.hypot(px_i - mx, py_i - my) - muzzle_off) * inv_bs)
                px, py = self._predict_enemy_pos(e, lt, open_ar)
                if not arena.has_wall_between_points(mx, my, px, py):
                    lead_ang = math.atan2(py - my, px - mx)
                    cand_list.append(lead_ang)
            if not arena.has_wall_between_points(mx, my, e.x, e.y):
                dir_ang = math.atan2(e.y - my, e.x - mx)
                cand_list.append(dir_ang)
                if lead_ang is None:
                    lead_ang = dir_ang
                if dist_euclid < 155.0 and dist_euclid < fallback_close_d:
                    fallback_close_d = dist_euclid
                    fallback_close_aim = ShotCandidate(
                        angle=lead_ang,
                        target_id=e.id,
                        score=105.0 * priority,
                        t_flight=dist_euclid / max(1.0, bullet_speed),
                        bounces=0,
                        is_laser=False,
                        is_preaim=True,
                    )

            # Explicit 3-Shot Rapid Fan Burst (0 -> +fan -> -fan) inside Kill Zone (48..245 px):
            # Covers [-40px, +40px] across a 100px corridor in 0.40s with ZERO gap against MPC dodgers!
            if (
                lead_ang is not None
                and burst_phase != 0
                and 48.0 < dist_euclid < 245.0
                and not arena.has_wall_between_points(mx, my, e.x, e.y)
            ):
                fan_rad = clamp(22.0 / max(80.0, dist_euclid), 0.085, 0.19)
                lx = e.x - math.sin(lead_ang) * 32.0
                ly = e.y + math.cos(lead_ang) * 32.0
                rx = e.x + math.sin(lead_ang) * 32.0
                ry = e.y - math.cos(lead_ang) * 32.0
                wc_l = arena.wall_clearance(lx, ly) if not arena.has_wall_between_points(e.x, e.y, lx, ly) else 0.0
                wc_r = arena.wall_clearance(rx, ry) if not arena.has_wall_between_points(e.x, e.y, rx, ry) else 0.0
                # Prefer enemy's active lateral dodge direction if moving laterally >45 px/s and not walled!
                v_lat = -math.sin(lead_ang) * evx + math.cos(lead_ang) * evy
                if v_lat > 45.0 and wc_l > 16.0:
                    open_sign = 1.0
                elif v_lat < -45.0 and wc_r > 16.0:
                    open_sign = -1.0
                else:
                    open_sign = 1.0 if wc_l >= wc_r else -1.0
                if burst_phase == 1:
                    off = fan_rad * open_sign
                else:
                    # Shot #3 fans opposite side (or half-step open side if opposite is walled!)
                    opp_wc = wc_r if open_sign > 0 else wc_l
                    off = (-fan_rad * open_sign) if opp_wc > 18.0 else (0.55 * fan_rad * open_sign)
                fan_ang = (lead_ang + off) % math.tau
                sx_f = mx + math.cos(fan_ang) * p.barrel_length
                sy_f = my + math.sin(fan_ang) * p.barrel_length
                if (
                    not arena.has_wall_between_points(mx, my, sx_f, sy_f)
                    and not arena.has_wall_between_points(
                        mx, my, mx + math.cos(fan_ang) * min(dist_euclid * 0.85, 110.0),
                        my + math.sin(fan_ang) * min(dist_euclid * 0.85, 110.0),
                    )
                    and self._is_shot_self_safe(
                        mx, my, fan_ang, me.id, bullet_speed, has_shotgun, enemies, me.speed
                    )
                ):
                    ang_err_f = abs(wrap_angle(fan_ang - mang))
                    t_f = dist_euclid / bullet_speed
                    sc_f = (122.0 * priority) / (1.0 + 0.78 * t_f + 0.55 * (ang_err_f / p.turn_speed))
                    if best is None or sc_f > best.score:
                        best = ShotCandidate(
                            angle=fan_ang,
                            target_id=e.id,
                            score=sc_f,
                            t_flight=t_f,
                            bounces=0,
                            is_laser=False,
                        )

            if idx < 2 and (mdist <= 5 or open_ar):
                t_est = min(1.05, (dist_euclid + 85.0) / bullet_speed)
                px1, py1 = self._predict_enemy_pos(e, t_est * 0.65, open_ar)
                cand_list.extend(self._mirror_angles_1bounce(mx, my, px1, py1, max_cells=3))

            if idx == 0 and mdist <= 3 and not cand_list:
                cand_list.extend(self._mirror_angles_2bounce(mx, my, e.x, e.y))

            hit_r_sq = (p.bullet_hit_radius - 1.0) ** 2
            for ang in cand_list:
                ux, uy = math.cos(ang), math.sin(ang)
                sx = mx + ux * p.barrel_length
                sy = my + uy * p.barrel_length
                if arena.has_wall_between_points(mx, my, sx, sy):
                    continue
                segs = arena.trace_ray_dda(sx, sy, ux * bullet_speed, uy * bullet_speed, 1.35, 2)
                for seg in segs:
                    epx, epy = self._predict_enemy_pos(e, (seg.t0 + seg.t1) * 0.5, open_ar)
                    d2, frac = min_dist_sq_point_segment(epx, epy, seg.x0, seg.y0, seg.x1, seg.y1)
                    if d2 > hit_r_sq:
                        d2_s, frac_s = min_dist_sq_point_segment(
                            e.x, e.y, seg.x0, seg.y0, seg.x1, seg.y1
                        )
                        if d2_s > hit_r_sq:
                            continue
                        d2, frac = d2_s, frac_s
                        epx, epy = e.x, e.y

                    hx = seg.x0 + frac * (seg.x1 - seg.x0)
                    hy = seg.y0 + frac * (seg.y1 - seg.y0)
                    if arena.has_wall_between_points(epx, epy, hx, hy):
                        continue
                    t_hit = seg.t0 + frac * (seg.t1 - seg.t0)
                    ang_err = abs(wrap_angle(ang - mang))
                    turn_t = ang_err / p.turn_speed
                    ricochet_bonus = (
                        1.20
                        if (seg.bounce_idx == 1 and arena.has_wall_between_points(mx, my, e.x, e.y))
                        else 1.0
                    )
                    score = (100.0 * priority * ricochet_bonus) / (
                        1.0 + 0.78 * t_hit + 0.60 * turn_t + 0.26 * seg.bounce_idx
                    )
                    if best is not None and score <= best.score:
                        break
                    if not self._is_shot_self_safe(
                        mx, my, ang, me.id, bullet_speed, has_shotgun, enemies, me.speed
                    ):
                        break
                    best = ShotCandidate(
                        angle=ang,
                        target_id=e.id,
                        score=score,
                        t_flight=t_hit,
                        bounces=seg.bounce_idx,
                        is_laser=False,
                    )
                    break

        if fallback_close_aim is not None:
            if best is None or (best.bounces >= 1 and fallback_close_d < 145.0):
                return fallback_close_aim
        return best

    def _mirror_angles_1bounce(
        self,
        mx: float,
        my: float,
        tx: float,
        ty: float,
        max_cells: int = 3,
    ) -> list[float]:
        arena = self.arena
        if not arena.is_grid_aligned:
            return []
        cs = arena.cell_size
        inv_cs = 1.0 / cs
        c0 = max(0, min(int(mx * inv_cs), int(tx * inv_cs)) - 1)
        c1 = min(arena.cols, max(int(mx * inv_cs), int(tx * inv_cs)) + 2)
        r0 = max(0, min(int(my * inv_cs), int(ty * inv_cs)) - 1)
        r1 = min(arena.rows, max(int(my * inv_cs), int(ty * inv_cs)) + 2)

        if c1 - c0 > max_cells * 2 + 2:
            mid_c = int((mx + tx) * 0.5 * inv_cs)
            c0 = max(0, mid_c - max_cells)
            c1 = min(arena.cols, mid_c + max_cells + 1)
        if r1 - r0 > max_cells * 2 + 2:
            mid_r = int((my + ty) * 0.5 * inv_cs)
            r0 = max(0, mid_r - max_cells)
            r1 = min(arena.rows, mid_r + max_cells + 1)

        angles: list[float] = []
        h_wall = arena.h_wall
        v_wall = arena.v_wall

        for r in range(r0, r1 + 1):
            has_h = False
            for c in range(max(0, c0), min(arena.cols, c1)):
                if h_wall[r][c]:
                    has_h = True
                    break
            if not has_h:
                continue
            wy = r * cs
            if (my - wy) * (ty - wy) <= 1.0:
                continue
            angles.append(math.atan2(2.0 * wy - ty - my, tx - mx))

        for c in range(c0, c1 + 1):
            has_v = False
            for r in range(max(0, r0), min(arena.rows, r1)):
                if v_wall[r][c]:
                    has_v = True
                    break
            if not has_v:
                continue
            wx = c * cs
            if (mx - wx) * (tx - wx) <= 1.0:
                continue
            angles.append(math.atan2(ty - my, 2.0 * wx - tx - mx))

        return angles

    def _mirror_angles_2bounce(
        self,
        mx: float,
        my: float,
        tx: float,
        ty: float,
    ) -> list[float]:
        arena = self.arena
        if not arena.is_grid_aligned:
            return []
        cs = arena.cell_size
        inv_cs = 1.0 / cs
        c_me = max(0, min(arena.cols - 1, int(mx * inv_cs)))
        r_me = max(0, min(arena.rows - 1, int(my * inv_cs)))
        c_t = max(0, min(arena.cols - 1, int(tx * inv_cs)))
        r_t = max(0, min(arena.rows - 1, int(ty * inv_cs)))

        c_lo = max(0, min(c_me, c_t) - 1)
        c_hi = min(arena.cols, max(c_me, c_t) + 2)
        r_lo = max(0, min(r_me, r_t) - 1)
        r_hi = min(arena.rows, max(r_me, r_t) + 2)

        angles: list[float] = []
        for r in range(r_lo, r_hi + 1):
            ry = 2.0 * (r * cs) - ty
            for c in range(c_lo, c_hi + 1):
                rx = 2.0 * (c * cs) - tx
                angles.append(math.atan2(ry - my, rx - mx))
        return angles

    # ------------------------------------------------------------------
    # Item Usage Strategy (Shield, Shotgun, Double-Item Combo)
    # ------------------------------------------------------------------
    def _decide_use_item(
        self,
        obs: Observation,
        me: Any,
        enemies: list[TankView],
        held_id: str | None,
        held_rem: float,
        has_shield: bool,
        has_shotgun: bool,
        imminent_unavoidable_hit: bool,
        going_for_powerup_dist: float,
    ) -> bool:
        if held_id is None or held_id == "laser":
            return False

        mx, my = me.x, me.y
        closest_e = min(enemies, key=lambda e: math.hypot(e.x - mx, e.y - my)) if enemies else None
        closest_d = math.hypot(closest_e.x - mx, closest_e.y - my) if closest_e else 9999.0
        has_los_closest = (
            closest_e is not None
            and not self.arena.has_wall_between_points(mx, my, closest_e.x, closest_e.y)
        )

        if held_id == "shield":
            if has_shield:
                return False
            if imminent_unavoidable_hit:
                return True
            if obs.final_showdown and enemies:
                return True
            if 24.5 <= going_for_powerup_dist <= 44.0:
                return True
            if closest_e is not None and closest_d < 245.0 and has_los_closest:
                e_to_me = math.atan2(my - closest_e.y, mx - closest_e.x)
                e_aim_err = abs(wrap_angle(e_to_me - closest_e.angle))
                e_shotgun = (
                    closest_e.active_weapon is not None and closest_e.active_weapon.id == "shotgun"
                )
                if e_aim_err < 0.42 or e_shotgun or closest_d < 165.0:
                    return True
            if held_rem < 0.45 and (closest_d < 600.0 or len(obs.bullets) > 0):
                return True
            return False

        if held_id == "shotgun":
            if has_shotgun or me.ammo < 2:
                return False
            if obs.final_showdown and enemies:
                return True
            if closest_e is not None:
                my_cid = self.arena.pos_to_cid(mx, my)
                e_cid = self.arena.pos_to_cid(closest_e.x, closest_e.y)
                mdist = self.arena.maze_dist(my_cid, e_cid)
                if (has_los_closest and closest_d < 360.0) or mdist <= 2:
                    return True
                if 24.5 <= going_for_powerup_dist <= 44.0 and mdist <= 5:
                    return True
                if held_rem < 0.45 and mdist <= 6:
                    return True
            return False

        return False

    # ------------------------------------------------------------------
    # Strategic Macro Navigation (2*W + 1*K Assertive Kill Hunting + Cover Escape)
    # ------------------------------------------------------------------
    def _select_nav_target(
        self,
        obs: Observation,
        me: Any,
        my_cid: int,
        enemies: list[TankView],
        has_shield: bool,
        has_shotgun: bool,
        held_id: str | None,
        elapsed: float,
    ) -> tuple[tuple[float, float], TankView | None, float, float]:
        p = self.params
        arena = self.arena
        mx, my = me.x, me.y
        n_cells = arena.cols * arena.rows
        my_c, my_r = arena.cid_to_cell(my_cid)
        low_ammo = me.ammo <= 1 and held_id != "laser"

        primary_enemy: TankView | None = None
        if enemies:
            best_e_score = -1e9
            for e in enemies:
                ecid = arena.pos_to_cid(e.x, e.y)
                md = arena.maze_dist(my_cid, ecid)
                ed = math.hypot(e.x - mx, e.y - my)
                neighbors_near = sum(
                    1
                    for o in enemies
                    if o.id != e.id and arena.maze_dist(ecid, arena.pos_to_cid(o.x, o.y)) <= 2
                )
                e_shield = any(b.id == "shield" and b.stacks > 0 for b in e.buffs)
                sc = -md * 1.45 - ed / 240.0
                if e_shield:
                    sc -= 2.0
                # Third-party opportunism: jump into active 1v1 fights for double kills!
                if neighbors_near == 1 and md <= 5:
                    sc += 1.3
                elif neighbors_near >= 2 and len(enemies) >= 4:
                    sc -= 1.6
                ang_e_to_me = math.atan2(my - e.y, mx - e.x)
                if abs(wrap_angle(ang_e_to_me - e.angle)) > 1.7:
                    sc += 1.1
                if ecid in self._warn_cids or ecid in self._hazard_cids:
                    sc += 1.3
                if arena.degree[ecid] == 1:
                    sc += 1.7
                if (
                    e.active_weapon is not None
                    and e.active_weapon.id == "laser"
                    and e.active_weapon.charge_timer > 0.0
                    and md <= 3
                ):
                    sc += 1.4
                if sc > best_e_score:
                    best_e_score = sc
                    primary_enemy = e

        urgency_evac = 0.0
        if my_cid in self._hazard_cids:
            urgency_evac = 4.0
        elif my_cid in self._warn_cids:
            t_left = self._warn_time_left(my_c, my_r, elapsed)
            d_safe = self._dist_to_safe[my_cid] if self._dist_to_safe else 1
            est_travel = d_safe * 1.25 + 3.2
            if t_left <= est_travel:
                urgency_evac = 2.4 + clamp((est_travel - t_left) * 0.8, 0.0, 2.8)
            else:
                urgency_evac = 0.8

        if obs.final_showdown:
            target_xy = self._select_showdown_waypoint(
                obs, me, enemies, primary_enemy, has_shield, has_shotgun, elapsed
            )
            pu_dist = 9999.0
            for pu in obs.powerups:
                if arena.pos_to_cid(pu.x, pu.y) not in self._hazard_cids:
                    d = math.hypot(pu.x - mx, pu.y - my)
                    if d < pu_dist:
                        pu_dist = d
            return (target_xy, primary_enemy, urgency_evac, pu_dist)

        tick = obs.match.tick
        pu_count = len(obs.powerups)
        need_replan = (
            (tick - self._nav_cache_tick) >= 5
            or my_cid != self._nav_cache_cid
            or pu_count != self._nav_cache_pu_count
            or low_ammo != self._nav_cache_low_ammo
            or urgency_evac >= 2.0
        )

        if not need_replan and (self._cached_nav_path or self._cached_pu_xy is not None):
            if self._cached_pu_xy is not None:
                pu_d = math.hypot(self._cached_pu_xy[0] - mx, self._cached_pu_xy[1] - my)
                if not self._cached_nav_path:
                    return (self._cached_pu_xy, primary_enemy, urgency_evac, pu_d)
                wp = self._path_cells_to_smooth_waypoint(self._cached_nav_path, mx, my)
                return (wp, primary_enemy, urgency_evac, pu_d)
            if self._cached_nav_path:
                wp = self._path_cells_to_smooth_waypoint(self._cached_nav_path, mx, my)
                return (wp, primary_enemy, urgency_evac, 9999.0)

        self._nav_cache_tick = tick
        self._nav_cache_cid = my_cid
        self._nav_cache_pu_count = pu_count
        self._nav_cache_low_ammo = low_ammo
        self._cached_pu_xy = None
        self._cached_nav_path = []

        cell_cost = [1.0] * n_cells
        for cid in self._hazard_cids:
            cell_cost[cid] = 80.0
        for cid in self._warn_cids:
            c, r = arena.cid_to_cell(cid)
            tl = self._warn_time_left(c, r, elapsed)
            cell_cost[cid] = 1.6 + 15.0 / max(0.5, tl)

        for cid in range(n_cells):
            if arena.degree[cid] <= 1:
                cell_cost[cid] += 1.4

        enemy_cids = [arena.pos_to_cid(e.x, e.y) for e in enemies]
        if not has_shield and not has_shotgun:
            for ec in enemy_cids:
                cell_cost[ec] += 5.0
        if len(enemies) >= 2:
            for cid in range(n_cells):
                close_cnt = 0
                for ec in enemy_cids:
                    if arena.maze_dist(cid, ec) <= 2:
                        close_cnt += 1
                if close_cnt >= 2:
                    cell_cost[cid] += 5.0 * (close_cnt - 1)

        blocked = self._hazard_cids if my_cid not in self._hazard_cids else None
        dist_from_me, parent = arena.shortest_distances_weighted([my_cid], cell_cost, blocked=blocked)

        # 1. Emergency Hazard Escape
        if my_cid in self._hazard_cids:
            best_safe = min(
                range(n_cells),
                key=lambda cid: (
                    0 if cid in self._safe_cells_set else (1 if cid not in self._hazard_cids else 2),
                    dist_from_me[cid],
                ),
            )
            self._cached_nav_path = self._reconstruct_path(my_cid, best_safe, parent)
            wp = self._path_cells_to_smooth_waypoint(self._cached_nav_path, mx, my)
            return (wp, primary_enemy, urgency_evac, 9999.0)

        # 2. Urgent Warning Evacuation
        if urgency_evac >= 1.5 and self._safe_cells_set:
            sc_cid = arena.cid(obs.safe_center[0], obs.safe_center[1])
            best_safe = min(
                self._safe_cells_set,
                key=lambda cid: dist_from_me[cid]
                + 0.25 * arena.maze_dist(cid, sc_cid)
                - 0.3 * arena.degree[cid],
            )
            self._cached_nav_path = self._reconstruct_path(my_cid, best_safe, parent)
            wp = self._path_cells_to_smooth_waypoint(self._cached_nav_path, mx, my)
            return (wp, primary_enemy, urgency_evac, 9999.0)

        # 3. Pre-Showdown Safe-Zone Entry
        if obs.match.time_left <= 16.0 and self._safe_cells_set and my_cid not in self._safe_cells_set:
            sc_cid = arena.cid(obs.safe_center[0], obs.safe_center[1])
            best_safe = min(
                self._safe_cells_set,
                key=lambda cid: dist_from_me[cid] + 0.2 * arena.maze_dist(cid, sc_cid),
            )
            self._cached_nav_path = self._reconstruct_path(my_cid, best_safe, parent)
            wp = self._path_cells_to_smooth_waypoint(self._cached_nav_path, mx, my)
            return (wp, primary_enemy, max(urgency_evac, 1.4), 9999.0)

        # 4. Powerup Valuation & Contention (scaled for 2P vs 6-8P and laser charge_duration)
        best_pu = None
        best_pu_score = 0.0
        best_pu_dist = 9999.0
        crowded = len(enemies) >= 4
        # Longer laser charge_duration lowers standalone laser reliability vs shield/shotgun
        laser_val_mult = clamp(0.15 / max(0.08, p.laser_charge_duration), 0.72, 1.10)
        item_values = {
            "shield": 13.5 if crowded else 12.0,
            "shotgun": 10.6 if crowded else 10.0,
            "laser": (13.0 if crowded else 11.5) * laser_val_mult,
        }
        held_val = item_values.get(held_id or "", 0.0)
        held_rem_nav = me.held_item.remaining_time if me.held_item is not None else 0.0

        for pu in obs.powerups:
            pu_cid = arena.pos_to_cid(pu.x, pu.y)
            if pu_cid in self._hazard_cids:
                continue
            d_me = dist_from_me[pu_cid]
            if d_me >= 1e8:
                continue
            md_me = arena.maze_dist(my_cid, pu_cid)
            if pu_cid in self._warn_cids:
                pc, pr = arena.cid_to_cell(pu_cid)
                tl = self._warn_time_left(pc, pr, elapsed)
                if md_me * 0.9 + 2.2 > tl:
                    continue

            val = item_values.get(pu.item_type, 6.0)
            if held_id is not None:
                if held_id == pu.item_type:
                    if held_rem_nav > 7.5:
                        continue
                    val *= 0.45
                elif held_id == "shield" and not has_shield:
                    # Double-item combo: pop shield at 24.5..44px then pick up weapon!
                    val *= 0.92 if pu.item_type == "shotgun" else 0.84
                elif held_id == "laser":
                    if pu.item_type == "shield" and not has_shield:
                        if md_me > 5:
                            continue
                        val *= 0.94 if held_rem_nav < 9.0 else 0.86
                    elif pu.item_type == "shotgun" and not has_shotgun and me.ammo >= 3:
                        if md_me > (3 if (held_rem_nav < 7.0 or obs.match.time_left < 28.0) else 2):
                            continue
                        val *= 0.86 if obs.match.time_left < 28.0 else 0.76
                    else:
                        continue
                elif held_val >= val:
                    val *= 0.40

            min_e_md = min((arena.maze_dist(ec, pu_cid) for ec in enemy_cids), default=99)
            if min_e_md + 1 < md_me or (min_e_md <= 1 and md_me >= 2 and not has_shield):
                val *= 0.32
            elif min_e_md >= md_me:
                val *= 1.25 if len(enemies) == 1 else 1.15

            score = val - d_me * 1.02
            if score > best_pu_score:
                best_pu_score = score
                best_pu = pu
                best_pu_dist = math.hypot(pu.x - mx, pu.y - my)

        if best_pu is not None and best_pu_score > 1.2:
            pu_cid = arena.pos_to_cid(best_pu.x, best_pu.y)
            self._cached_pu_xy = (best_pu.x, best_pu.y)
            if pu_cid == my_cid:
                return ((best_pu.x, best_pu.y), primary_enemy, urgency_evac, best_pu_dist)
            self._cached_nav_path = self._reconstruct_path(my_cid, pu_cid, parent)
            wp = self._path_cells_to_smooth_waypoint(self._cached_nav_path, mx, my)
            return (wp, primary_enemy, urgency_evac, best_pu_dist)

        # 5. Assertive Kill Hunting & Isolated Predator Execution
        if primary_enemy is not None:
            e_cid = arena.pos_to_cid(primary_enemy.x, primary_enemy.y)
            e_shield = any(b.id == "shield" and b.stacks > 0 for b in primary_enemy.buffs)
            e_shotgun = (
                primary_enemy.active_weapon is not None
                and primary_enemy.active_weapon.id == "shotgun"
            )
            other_enemy_close = any(
                arena.maze_dist(e_cid, ec) <= 2 or arena.maze_dist(my_cid, ec) <= 2
                for e2, ec in zip(enemies, enemy_cids)
                if e2.id != primary_enemy.id
            )
            isolated_prey = (
                (not other_enemy_close)
                and (not e_shield)
                and (not e_shotgun)
                and (not low_ammo)
                and (me.ammo >= 3 or has_shield or has_shotgun)
            )
            pe_d = max(1.0, math.hypot(mx - primary_enemy.x, my - primary_enemy.y))
            pe_los = not arena.has_wall_between_points(mx, my, primary_enemy.x, primary_enemy.y)
            evx, evy = self.enemy_vel.get(primary_enemy.id, (0.0, 0.0))
            pe_rushing = (
                pe_d < 360.0
                and pe_los
                and ((evx * (mx - primary_enemy.x) + evy * (my - primary_enemy.y)) / pe_d) > 65.0
            )

            # Direct LOS Predator Lock: push straight into execution range on an isolated NON-RUSHING target!
            # (Against a corridor rusher, NEVER dive into their barrel — let Dijkstra kite into an open junction!)
            if (
                isolated_prey
                and pe_los
                and not pe_rushing
                and pe_d < 360.0
                and my_cid not in self._hazard_cids
                and my_cid not in self._warn_cids
                and e_cid not in self._hazard_cids
            ):
                return ((primary_enemy.x, primary_enemy.y), primary_enemy, urgency_evac, 9999.0)

            if low_ammo:
                desired_md = 4
            elif pe_rushing and not has_shield and not has_shotgun:
                # Kite away from corridor blitzer into an open junction while counter-firing!
                desired_md = 3 if pe_d < 175.0 else 2
            elif (e_shield or e_shotgun) and not has_shotgun and not has_shield:
                desired_md = 3
            elif isolated_prey and not pe_los:
                # Never park behind an L-corner with los=0: push around the corner to acquire LOS!
                desired_md = 0
            elif isolated_prey:
                desired_md = 1
            elif (
                has_shield
                or has_shotgun
                or me.ammo >= 4
                or len(enemies) <= 2
                or obs.match.time_left < 35.0
            ):
                desired_md = 2
            else:
                desired_md = 3

            sc_cid = arena.cid(obs.safe_center[0], obs.safe_center[1])
            if obs.match.time_left <= 13.0:
                center_bias = 0.65
            elif obs.match.time_left < 72.0:
                center_bias = 0.34
            else:
                center_bias = 0.12

            best_cell = my_cid
            best_score = -1e9

            for cid in range(n_cells):
                d_me = dist_from_me[cid]
                if d_me > 15.0 or cid in self._hazard_cids:
                    continue
                md_target = arena.maze_dist(cid, e_cid)
                sc = -abs(md_target - desired_md) * 2.5 - d_me * 0.45
                if md_target <= 1 and not (isolated_prey and not pe_rushing) and not has_shield and not has_shotgun:
                    sc -= 4.5
                deg = arena.degree[cid]
                if deg >= 3:
                    sc += 2.4
                elif deg == 2:
                    sc += 1.0
                else:
                    sc -= 3.5

                # When hunting without LOS, reward cells that actually establish LOS around corners!
                if not pe_los and not low_ammo and md_target >= 1 and md_target <= 3:
                    cx_l, cy_l = arena.cid_center(cid)
                    if not arena.has_wall_between_points(cx_l, cy_l, primary_enemy.x, primary_enemy.y):
                        sc += 3.0

                # Against a corridor rusher when low/reloading, favor an off-corridor corner cell!
                if pe_rushing and low_ammo:
                    cx_c, cy_c = arena.cid_center(cid)
                    if arena.has_wall_between_points(cx_c, cy_c, primary_enemy.x, primary_enemy.y):
                        sc += 3.5

                if self._safe_cells_set:
                    if cid in self._safe_cells_set:
                        sc += 2.4
                    else:
                        sc -= 3.2
                sc -= arena.maze_dist(cid, sc_cid) * center_bias

                if len(enemies) >= 2:
                    others_close = sum(
                        1 for ec in enemy_cids if ec != e_cid and arena.maze_dist(cid, ec) <= 2
                    )
                    sc -= others_close * 3.8

                if cid == self._last_goal_cid and elapsed - self._last_goal_time < 1.3:
                    sc += 0.6

                if sc > best_score:
                    best_score = sc
                    best_cell = cid

            if best_cell != self._last_goal_cid:
                self._last_goal_cid = best_cell
                self._last_goal_time = elapsed

            if best_cell == my_cid:
                # Never park behind an L-corner when hunting with los=0: advance one cell along path!
                if not pe_los and not low_ammo and e_cid != my_cid and dist_from_me[e_cid] < 1e8:
                    chase_path = self._reconstruct_path(my_cid, e_cid, parent)
                    if chase_path and chase_path[0] not in self._hazard_cids:
                        self._cached_nav_path = chase_path[:2]
                        wp = self._path_cells_to_smooth_waypoint(self._cached_nav_path, mx, my)
                        return (wp, primary_enemy, urgency_evac, 9999.0)
                return (
                    self._local_micro_position(mx, my, my_cid, primary_enemy),
                    primary_enemy,
                    urgency_evac,
                    9999.0,
                )
            self._cached_nav_path = self._reconstruct_path(my_cid, best_cell, parent)
            wp = self._path_cells_to_smooth_waypoint(self._cached_nav_path, mx, my)
            return (wp, primary_enemy, urgency_evac, 9999.0)

        sc_x, sc_y = cell_center(obs.safe_center[0], obs.safe_center[1], p.cell_size)
        return ((sc_x, sc_y), None, urgency_evac, 9999.0)

    def _select_showdown_waypoint(
        self,
        obs: Observation,
        me: Any,
        enemies: list[TankView],
        primary: TankView | None,
        has_shield: bool,
        has_shotgun: bool,
        elapsed: float,
    ) -> tuple[float, float]:
        arena = self.arena
        mx, my = me.x, me.y
        sc_x, sc_y = cell_center(obs.safe_center[0], obs.safe_center[1], arena.cell_size)

        if elapsed - self.strafe_switch_t > 1.2:
            self.strafe_dir = -self.strafe_dir
            self.strafe_switch_t = elapsed

        # In Final Showdown (open arena, 1.5x fast bullets), prioritize shield > shotgun >> laser
        best_sd_pu = None
        best_sd_pu_sc = 0.0
        held_sd = me.held_item.id if me.held_item is not None else None
        for pu in obs.powerups:
            if arena.pos_to_cid(pu.x, pu.y) in self._hazard_cids:
                continue
            d = math.hypot(pu.x - mx, pu.y - my)
            if pu.item_type == "shield":
                if d < 290.0:
                    sc_pu = 340.0 - d
                    if sc_pu > best_sd_pu_sc:
                        best_sd_pu_sc = sc_pu
                        best_sd_pu = pu
            elif pu.item_type == "shotgun":
                if d < 255.0 and not has_shotgun:
                    sc_pu = 290.0 - d
                    if sc_pu > best_sd_pu_sc:
                        best_sd_pu_sc = sc_pu
                        best_sd_pu = pu
            elif pu.item_type == "laser":
                if d < 145.0 and held_sd is None and not has_shotgun:
                    sc_pu = 165.0 - d
                    if sc_pu > best_sd_pu_sc:
                        best_sd_pu_sc = sc_pu
                        best_sd_pu = pu
        if best_sd_pu is not None:
            return (best_sd_pu.x, best_sd_pu.y)

        if primary is None:
            return (sc_x, sc_y)

        dx = primary.x - mx
        dy = primary.y - my
        dist = max(1.0, math.hypot(dx, dy))
        ux, uy = dx / dist, dy / dist
        px, py = -uy * self.strafe_dir, ux * self.strafe_dir

        desired_dist = 195.0 if (has_shotgun or has_shield) else 275.0
        radial = clamp((dist - desired_dist) / 130.0, -0.85, 0.85)
        cx_pull = (sc_x - mx) * 0.0032
        cy_pull = (sc_y - my) * 0.0032

        rep_x = rep_y = 0.0
        for e in enemies:
            if e.id == primary.id:
                continue
            edx = mx - e.x
            edy = my - e.y
            ed = math.hypot(edx, edy)
            if 1.0 < ed < 300.0:
                w = (300.0 - ed) / 300.0
                rep_x += (edx / ed) * w * 0.95
                rep_y += (edy / ed) * w * 0.95

        gx = mx + (ux * radial + px * 1.05 + cx_pull + rep_x) * 140.0
        gy = my + (uy * radial + py * 1.05 + cy_pull + rep_y) * 140.0
        gx = clamp(gx, 48.0, arena.width - 48.0)
        gy = clamp(gy, 48.0, arena.height - 48.0)
        if arena.pos_to_cid(gx, gy) in self._hazard_cids:
            return (sc_x, sc_y)
        return (gx, gy)

    def _local_micro_position(
        self,
        mx: float,
        my: float,
        my_cid: int,
        enemy: TankView,
    ) -> tuple[float, float]:
        arena = self.arena
        cx, cy = arena.cid_center(my_cid)
        dx = enemy.x - mx
        dy = enemy.y - my
        dist = max(1.0, math.hypot(dx, dy))
        px, py = -dy / dist * self.strafe_dir, dx / dist * self.strafe_dir
        tx = cx + px * 26.0
        ty = cy + py * 26.0
        # Keep dynamic weave point safely off cell walls (>=26px clearance)
        c, r = arena.cid_to_cell(my_cid)
        cs = arena.cell_size
        x0, x1 = c * cs, (c + 1) * cs
        y0, y1 = r * cs, (r + 1) * cs
        if arena.is_grid_aligned:
            if arena.v_wall[r][c] and tx < x0 + 26.0:
                tx = x0 + 26.0
            if arena.v_wall[r][c + 1] and tx > x1 - 26.0:
                tx = x1 - 26.0
            if arena.h_wall[r][c] and ty < y0 + 26.0:
                ty = y0 + 26.0
            if arena.h_wall[r + 1][c] and ty > y1 - 26.0:
                ty = y1 - 26.0
        return (tx, ty)

    def _reconstruct_path(self, start_cid: int, goal_cid: int, parent: list[int]) -> list[int]:
        if start_cid == goal_cid or parent[goal_cid] == -1:
            return [goal_cid]
        path: list[int] = []
        cur = goal_cid
        limit = self.arena.cols * self.arena.rows
        while cur != -1 and cur != start_cid and limit > 0:
            path.append(cur)
            cur = parent[cur]
            limit -= 1
        path.reverse()
        return path if path else [goal_cid]

    def _path_cells_to_smooth_waypoint(
        self,
        path: list[int],
        mx: float,
        my: float,
    ) -> tuple[float, float]:
        arena = self.arena
        if not path:
            return (mx, my)
        r_clear = self.params.tank_radius + 5.0
        best_xy = arena.cid_center(path[0])
        for idx in range(min(4, len(path))):
            tx, ty = arena.cid_center(path[idx])
            dx = tx - mx
            dy = ty - my
            d = math.hypot(dx, dy)
            if d < 5.0:
                best_xy = (tx, ty)
                continue
            nx, ny = -dy / d * r_clear, dx / d * r_clear
            if (
                not arena.has_wall_between_points(mx, my, tx, ty)
                and not arena.has_wall_between_points(mx + nx, my + ny, tx + nx, ty + ny)
                and not arena.has_wall_between_points(mx - nx, my - ny, tx - nx, ty - ny)
            ):
                best_xy = (tx, ty)
            else:
                break
        return best_xy

    # ------------------------------------------------------------------
    # Receding-Horizon Inertial Motion Planner (Full-Speed Forward + Anti-Rusher Snap!)
    # ------------------------------------------------------------------
    def _plan_motion(
        self,
        obs: Observation,
        me: Any,
        my_cid: int,
        enemies: list[TankView],
        primary_enemy: TankView | None,
        bullet_tracks: list[BulletTrack],
        laser_threats: list[LaserThreat],
        nav_target: tuple[float, float],
        aim_angle: float | None,
        aim_priority: float,
        aim_is_laser: bool,
        aim_is_preaim: bool,
        urgency_evac: float,
        has_shield: bool,
        has_shotgun: bool,
        held_id: str | None,
        going_for_powerup_dist: float = 9999.0,
    ) -> tuple[int, int, bool, bool]:
        p = self.params
        arena = self.arena
        mx, my, mang, mspd = me.x, me.y, me.angle, me.speed
        inv_cs = 1.0 / arena.cell_size

        nearby_obstacles = tuple(
            CircleTarget(e.id, e.x, e.y, p.tank_radius)
            for e in enemies
            if abs(e.x - mx) < 155.0 and abs(e.y - my) < 155.0
        )

        hit_r = p.bullet_hit_radius + 2.8   # 20.8 px hard avoidance radius
        hit_r_sq = hit_r * hit_r

        # Precompute top-3 closest relevant enemies FIRST so MPC lookahead & soft buffer adapt to combat regime!
        # Tuple: (ex, ey, eux, euy, dist, e_aiming_at_me, behind_me, has_los_start, is_rushing, e_back_turned, e_dang, e_empty, e_ready)
        near_enemies: list[
            tuple[float, float, float, float, float, bool, bool, bool, bool, bool, bool, bool, bool]
        ] = []
        cand_near = sorted(enemies, key=lambda e: (e.x - mx) * (e.x - mx) + (e.y - my) * (e.y - my))[:3]
        second_enemy_d = (
            math.hypot(cand_near[1].x - mx, cand_near[1].y - my) if len(cand_near) >= 2 else 9999.0
        )
        closest_retreating = False
        for e in cand_near:
            ed = math.hypot(e.x - mx, e.y - my)
            if ed < 460.0:
                los0 = not arena.has_wall_between_points(e.x, e.y, mx, my)
                if los0 or ed < 260.0:
                    eux, euy = math.cos(e.angle), math.sin(e.angle)
                    dx_em = (mx - e.x) / max(1.0, ed)
                    dy_em = (my - e.y) / max(1.0, ed)
                    dot_em = dx_em * eux + dy_em * euy
                    aiming_at_me = dot_em > 0.60
                    e_back_turned = dot_em < -0.35
                    ang_to_e = math.atan2(e.y - my, e.x - mx)
                    behind_me = abs(wrap_angle(ang_to_e - mang)) > 1.45
                    evx, evy = self.enemy_vel.get(e.id, (0.0, 0.0))
                    closing = evx * dx_em + evy * dy_em
                    is_rushing = los0 and closing > 65.0 and ed < 420.0
                    if not near_enemies and los0 and (closing < -25.0 or not aiming_at_me):
                        closest_retreating = True
                    e_sh = any(b.id == "shield" and b.stacks > 0 for b in e.buffs)
                    e_sg = (
                        e.active_weapon is not None
                        and e.active_weapon.id == "shotgun"
                    )
                    e_am = self.enemy_ammo_est.get(e.id, p.max_ammo)
                    e_cd = self.enemy_cd_est.get(e.id, 0.0)
                    e_empty = e_am <= 0
                    e_ready = (e_am >= 1) and (e_cd <= 0.06)
                    near_enemies.append(
                        (
                            e.x, e.y, eux, euy, ed, aiming_at_me, behind_me,
                            los0, is_rushing, e_back_turned, e_sh or e_sg, e_empty, e_ready,
                        )
                    )

        has_los_enemy = any(ne[7] for ne in near_enemies)
        has_rusher = any(ne[8] for ne in near_enemies)
        closest_los_dist = min((ne[4] for ne in near_enemies if ne[7]), default=9999.0)

        # Regime-Adaptive MPC Dodge Tuning:
        # - Close-Quarters Blitz / Anti-Rusher (<165px or rushing): crisp 24.5px soft buffer & 0.28s dwell
        #   so distant corridor echoes NEVER freeze close-range counter-aim!
        # - Mid/Long-Range Gunfight (>=165px, non-rushing): 26.0px soft buffer & 0.55s dwell + strong axis-clear
        #   so tank NEVER backs straight down oncoming mid-range bullet lines!
        close_blitz = has_rusher or closest_los_dist < 165.0
        soft_r = p.bullet_hit_radius + (6.5 if close_blitz else (9.5 if obs.final_showdown else 8.0))
        soft_r_sq = soft_r * soft_r
        soft_w = 4.5 if close_blitz else 6.0
        max_check_t = 0.85 if close_blitz else 1.05
        dwell_mult = 0.32 if close_blitz else 0.48
        oncoming_w = (4.5 if close_blitz else 8.5) * (1.25 if obs.final_showdown else 1.0)
        raw_segs: list[
            tuple[float, tuple[float, float, float, float, float, float, int, str, float, float, float, float, float, float]]
        ] = []
        me_id = me.id
        sd_on = p.self_damage_enabled
        sd_grace = p.self_damage_grace

        for tr in bullet_tracks:
            oid = tr.owner_id
            sage = tr.start_age
            b_alr = tr.bounces_already
            inv_spd = 1.0 / max(1.0, tr.speed)
            for seg in tr.segments:
                if seg.t0 >= max_check_t:
                    break
                if seg.t1 <= 0.0:
                    continue
                b_made = b_alr + seg.bounce_idx
                if oid == me_id and (not sd_on or (b_made == 0 and sage + seg.t1 < sd_grace)):
                    continue
                sx0, sy0, sx1, sy1 = seg.x0, seg.y0, seg.x1, seg.y1
                mnx = sx0 if sx0 < sx1 else sx1
                mxx = sx1 if sx0 < sx1 else sx0
                mny = sy0 if sy0 < sy1 else sy1
                mxy = sy1 if sy0 < sy1 else sy0
                # Exact reachability-cone cull: tank can move at most 150 * t_cap from (mx, my)
                t_cap = seg.t1 if seg.t1 < max_check_t else max_check_t
                reach_r = 150.0 * t_cap + soft_r + 12.0
                if reach_r > 150.0:
                    reach_r = 150.0
                if (
                    mx < mnx - reach_r
                    or mx > mxx + reach_r
                    or my < mny - reach_r
                    or my > mxy + reach_r
                ):
                    continue
                d2_now, _ = min_dist_sq_point_segment(mx, my, sx0, sy0, sx1, sy1)
                if d2_now > reach_r * reach_r:
                    continue
                d_now = math.sqrt(d2_now)
                urg = seg.t0 * 140.0 + d_now - (60.0 if d_now < hit_r + 15.0 else 0.0)
                raw_segs.append(
                    (
                        urg,
                        (
                            sx0, sy0, seg.vx, seg.vy, seg.t0, seg.t1,
                            b_made, oid, sage,
                            mnx - soft_r, mxx + soft_r, mny - soft_r, mxy + soft_r,
                            inv_spd,
                        ),
                    )
                )

        # Keep up to 28 mathematically-reachable segments (zero blindness even in 8P bullet storms!)
        if len(raw_segs) > 28:
            raw_segs.sort(key=lambda item: item[0])
            flat_segs = [item[1] for item in raw_segs[:28]]
        else:
            flat_segs = [item[1] for item in raw_segs]

        oncoming_rays: list[tuple[float, float, float, float]] = []
        for fs in flat_segs:
            if fs[4] < 0.85:
                bux = fs[2] * fs[13]
                buy = fs[3] * fs[13]
                rx = mx - fs[0]
                ry = my - fs[1]
                proj = rx * bux + ry * buy
                if -20.0 <= proj <= (fs[5] - fs[4]) * (1.0 / fs[13]) + 60.0:
                    if abs(rx * buy - ry * bux) < 34.0:
                        oncoming_rays.append((fs[0], fs[1], bux, buy))

        # Detect actively threatening enemy charging lasers (within 48 px of us)
        threat_laser_seg: RaySegment | None = None
        threat_laser_ft = 99.0
        if laser_threats:
            for lt in laser_threats:
                for seg in lt.segments:
                    d2_l, frac_l = min_dist_sq_point_segment(mx, my, seg.x0, seg.y0, seg.x1, seg.y1)
                    if d2_l < 48.0 * 48.0:
                        qx = seg.x0 + frac_l * (seg.x1 - seg.x0)
                        qy = seg.y0 + frac_l * (seg.y1 - seg.y0)
                        if not arena.has_wall_between_points(mx, my, qx, qy):
                            if lt.fire_time < threat_laser_ft:
                                threat_laser_ft = lt.fire_time
                                threat_laser_seg = seg

        has_threats = bool(flat_segs or laser_threats)

        nav_dx = nav_target[0] - mx
        nav_dy = nav_target[1] - my
        nav_dist = math.hypot(nav_dx, nav_dy)
        nav_ang = math.atan2(nav_dy, nav_dx) if nav_dist > 2.0 else mang
        nav_diff_fwd = wrap_angle(nav_ang - mang)

        # Sharp multi-scale rollout schedule:
        # Laser threat: high-res 0.017/0.033s steps through 0.25s so 0.21s curved escapes are sub-pixel exact!
        # Bullet threat: 2x dt1 + 2x dt2 + 7x dt3 = 0.450s active + 0.55s smooth dwell = 1.00s
        # Calm:   6x dt3 = 0.300s active
        dt1 = p.dt
        dt2 = p.dt * 2.0
        dt3 = p.dt * 3.0
        if threat_laser_seg is not None:
            step_dts = (dt1, dt1, dt2, dt2, dt2, dt2, dt2, dt2, dt3, dt3, dt3, dt3)
            dwell_extra = 0.28 if close_blitz else 0.50
        elif has_threats:
            step_dts = (dt1, dt1, dt2, dt2, dt3, dt3, dt3, dt3, dt3, dt3, dt3)
            dwell_extra = 0.28 if close_blitz else 0.55
        else:
            step_dts = (dt3, dt3, dt3, dt3, dt3, dt3)
            dwell_extra = 0.0

        # Candidate maneuver specs: (m1, t1, m2, t2, sw, track_ang, track_after_sw)
        candidates: list[tuple[int, int, int, int, int, float | None, bool]] = [
            (1, 0, 1, 0, 99, None, False),
            (1, -1, 1, -1, 99, None, False),
            (1, 1, 1, 1, 99, None, False),
            (0, 0, 0, 0, 99, None, False),
            (0, -1, 0, -1, 99, None, False),
            (0, 1, 0, 1, 99, None, False),
            (-1, 0, -1, 0, 99, None, False),
            (-1, -1, -1, -1, 99, None, False),
            (-1, 1, -1, 1, 99, None, False),
        ]

        if has_threats:
            # Only unleash full-speed forward slalom against retreating/turned-away prey (NEVER into a waiting blitzer!)
            if not has_rusher and closest_retreating and closest_los_dist > 120.0:
                candidates.extend([
                    (1, -1, 1, 0, 4, None, False),
                    (1, 1, 1, 0, 4, None, False),
                ])
            candidates.extend([
                (0, -1, 1, 0, 4, None, False),
                (0, 1, 1, 0, 4, None, False),
                (-1, -1, -1, 0, 4, None, False),
                (-1, 1, -1, 0, 4, None, False),
            ])

        # Dedicated Perpendicular Laser-Escape Rollouts (exploits full 0.21s dodge window!)
        if threat_laser_seg is not None:
            bux = threat_laser_seg.vx
            buy = threat_laser_seg.vy
            perp1 = math.atan2(bux, -buy) % math.tau
            perp2 = math.atan2(-bux, buy) % math.tau
            for p_ang in (perp1, perp2):
                df = wrap_angle(p_ang - mang)
                tf = 1 if df > 0.04 else (-1 if df < -0.04 else 0)
                candidates.append((1, tf, 1, tf, 0, p_ang, False))
                r_ang = (p_ang + math.pi) % math.tau
                dr = wrap_angle(r_ang - mang)
                tr = 1 if dr > 0.04 else (-1 if dr < -0.04 else 0)
                candidates.append((-1, tr, -1, tr, 0, r_ang, False))
            candidates.extend([
                (1, -1, 1, 0, 2, None, False),
                (1, 1, 1, 0, 2, None, False),
                (1, -1, 1, 0, 3, None, False),
                (1, 1, 1, 0, 3, None, False),
                (-1, -1, -1, 0, 2, None, False),
                (-1, 1, -1, 0, 2, None, False),
            ])

        # Active Pull-Off-Wall & Wall-Tangent Glide whenever near a wall (<28px)
        start_wc, _ = arena.wall_clearance_and_walls(mx, my, 24.0)
        if start_wc < 28.0:
            if start_wc < 22.0:
                ccx, ccy = arena.cid_center(my_cid)
                unstick_ang = math.atan2(ccy - my, ccx - mx)
                ud = wrap_angle(unstick_ang - mang)
                t_u = 1 if ud > 0.05 else (-1 if ud < -0.05 else 0)
                m_u = 1 if abs(ud) < 1.25 else -1
                candidates.append(
                    (m_u, t_u, m_u, t_u, 0, unstick_ang if m_u == 1 else wrap_angle(unstick_ang + math.pi), False)
                )
            if arena.is_grid_aligned and start_wc < 20.0:
                mc_w, mr_w = arena.cid_to_cell(my_cid)
                cs_w = arena.cell_size
                x0_w, y0_w = mc_w * cs_w, mr_w * cs_w
                near_h_w = (arena.h_wall[mr_w][mc_w] and (my - y0_w) < 21.0) or (
                    arena.h_wall[mr_w + 1][mc_w] and (y0_w + cs_w - my) < 21.0
                )
                near_v_w = (arena.v_wall[mr_w][mc_w] and (mx - x0_w) < 21.0) or (
                    arena.v_wall[mr_w][mc_w + 1] and (x0_w + cs_w - mx) < 21.0
                )
                slide_angs: list[float] = []
                if near_h_w:
                    away_y = 0.22 if (my - y0_w) < cs_w * 0.5 else -0.22
                    slide_angs.append(math.atan2(away_y, 1.0) % math.tau)
                    slide_angs.append(math.atan2(away_y, -1.0) % math.tau)
                elif near_v_w:
                    away_x = 0.22 if (mx - x0_w) < cs_w * 0.5 else -0.22
                    slide_angs.append(math.atan2(1.0, away_x) % math.tau)
                    slide_angs.append(math.atan2(-1.0, away_x) % math.tau)
                for s_ang in slide_angs:
                    sd_a = wrap_angle(s_ang - mang)
                    ts_a = 1 if sd_a > 0.05 else (-1 if sd_a < -0.05 else 0)
                    ms_a = 1 if abs(sd_a) < 1.25 else -1
                    trk_s = s_ang if ms_a == 1 else (s_ang + math.pi) % math.tau
                    candidates.append((ms_a, ts_a, ms_a, ts_a, 0, trk_s, False))
            if near_enemies and arena.neighbors[my_cid]:
                ne0 = near_enemies[0]
                best_nb = max(
                    arena.neighbors[my_cid],
                    key=lambda nb: math.hypot(
                        arena.cid_center(nb)[0] - ne0[0], arena.cid_center(nb)[1] - ne0[1]
                    ),
                )
                nbx, nby = arena.cid_center(best_nb)
                esc_ang = math.atan2(nby - my, nbx - mx)
                ed_u = wrap_angle(esc_ang - mang)
                t_e = 1 if ed_u > 0.05 else (-1 if ed_u < -0.05 else 0)
                m_e = 1 if abs(ed_u) < 1.15 else 0
                candidates.append((m_e, t_e, 1, t_e, 2, esc_ang, False))

        if aim_angle is not None:
            ad = wrap_angle(aim_angle - mang)
            half_step = p.turn_speed * p.dt * 0.55
            t0 = 1 if ad > half_step else (-1 if ad < -half_step else 0)
            for mv in (1, 0, -1):
                candidates.append((mv, t0, mv, t0, 0, aim_angle, False))
            # Dedicated 2-phase "Sidestep-Then-Snap-Aim" (both straight perpendicular & arc!)
            # Breaks perpendicular dodge paralysis against full-speed corridor blitzers!
            if has_threats and (has_rusher or (has_los_enemy and me.ammo >= 1 and not aim_is_preaim)):
                candidates.append((1, 0, 1, t0, 3, aim_angle, True))
                candidates.append((-1, 0, -1, t0, 3, aim_angle, True))
                candidates.append((1, -1, 1, t0, 4, aim_angle, True))
                candidates.append((1, 1, 1, t0, 4, aim_angle, True))
                candidates.append((-1, -1, -1, t0, 5, aim_angle, True))
                candidates.append((-1, 1, -1, t0, 5, aim_angle, True))

        # Full-speed FORWARD navigation rollout (NO reverse crawling on multi-cell travel!)
        if nav_dist > 8.0:
            t_fwd = 1 if nav_diff_fwd > 0.05 else (-1 if nav_diff_fwd < -0.05 else 0)
            m_fwd = 1 if abs(nav_diff_fwd) < 1.10 else 0
            candidates.append((m_fwd, t_fwd, 1, t_fwd, 0, nav_ang, False))

        aim_err_now = abs(wrap_angle(aim_angle - mang)) if aim_angle is not None else 3.14
        low_ammo = me.ammo <= 1 and held_id != "laser"
        predator_mode = (
            bool(near_enemies)
            and near_enemies[0][7]
            and second_enemy_d > 380.0
            and len(flat_segs) <= 6
            and not near_enemies[0][10]
            and (me.ammo >= 3 or has_shield or has_shotgun)
            and not low_ammo
            and urgency_evac < 1.2
            and my_cid not in self._hazard_cids
        )
        want_cover = (
            has_los_enemy
            and not has_shield
            and not predator_mode
            and not obs.final_showdown
            and (low_ammo or me.fire_cooldown > 0.05 or (aim_err_now > 0.45 and not has_rusher))
        )
        ready_to_snap = (
            aim_angle is not None
            and not aim_is_preaim
            and aim_err_now < 0.30
            and me.fire_cooldown <= 0.08
            and (me.ammo >= 1 or held_id == "laser" or obs.final_showdown)
        )
        any_oncoming = bool(oncoming_rays)
        laser_lock_boost = (
            aim_is_laser
            and held_id == "laser"
            and aim_priority >= 125.0
            and not any_oncoming
            and threat_laser_seg is None
        )
        # Pure safe transit ONLY when NO enemy is nearby (LOS <460 or corner <260),
        # NO oncoming bullets, traveling >65px, and not actively aiming a live shot!
        # In transit: force full 150 px/s forward cruising.
        # In combat proximity: NEVER penalize backpedaling or spin our back to an enemy!
        in_transit = (
            (not near_enemies)
            and (not any_oncoming)
            and (nav_dist > 65.0)
            and (aim_angle is None or aim_is_preaim)
        )

        best_score = -1e18
        best_first_move = 0
        best_first_turn = 0
        min_imminent_hits = 999
        any_bullet_close = False
        best_s1_by_key: dict[
            tuple[int, int],
            tuple[float, int, int, float, float, float, float, float, float],
        ] = {}

        rad = p.tank_radius
        f_spd = p.forward_speed
        b_spd = p.backward_speed
        acc = p.acceleration
        dec = p.deceleration
        t_spd = p.turn_speed
        half_tick_ang = t_spd * dt1 * 0.55
        elapsed_now = obs.match.elapsed
        my_c_w, my_r_w = arena.cid_to_cell(my_cid)
        my_warn_tl = self._warn_time_left(my_c_w, my_r_w, elapsed_now) if my_cid in self._warn_cids else 99.0
        d_safe_now = self._dist_to_safe[my_cid] if self._dist_to_safe else 0
        any_warn_expiring = bool(self.warn_first_seen) and (
            elapsed_now - min(self.warn_first_seen.values()) >= p.ffa_flood_warning_sec - 2.4
        )
        has_urgent_warn = bool(self._warn_cids) and (
            my_warn_tl <= max(2.8, d_safe_now * 1.15 + 1.0)
            or urgency_evac >= 1.8
            or any_warn_expiring
        )
        warn_cids = self._warn_cids
        hazard_cids = self._hazard_cids
        poison_lim = p.ffa_poison_tick_interval - 0.08
        step_fast = arena.step_tank_fast
        has_wall = arena.has_wall_between_points
        lethal_base = 260000.0 if has_shield else 1300000.0

        # Precompute front-loaded progressive aim weights:
        # Keep aiming at ammo==1 ONLY in active close-range duels (<175px or rusher),
        # so mid/long-range ammo==1 still sprints full speed for powerups & cover!
        track_aim_prog = (
            aim_angle is not None
            and urgency_evac < 2.5
            and (not low_ammo or (me.ammo >= 1 and (closest_los_dist < 175.0 or has_rusher)))
        )
        if track_aim_prog:
            raw_aw: list[float] = []
            t_acc = 0.0
            for sdt in step_dts:
                t_acc += sdt
                raw_aw.append(sdt * (1.35 - t_acc))
            aw_sum = sum(raw_aw)
            aim_step_w = tuple(w / aw_sum for w in raw_aw)
            start_aim_err = aim_err_now
            if aim_is_preaim:
                aim_w = aim_priority
            elif closest_los_dist < 108.0 and me.ammo >= 1:
                aim_w = clamp(aim_priority * 4.80, 520.0, 1050.0)
            elif closest_los_dist < 165.0 and me.ammo >= 1:
                aim_w = clamp(aim_priority * 4.00, 400.0, 860.0)
            elif (has_rusher or closest_los_dist < 250.0) and me.ammo >= 1:
                aim_w = clamp(aim_priority * 2.90, 220.0, 640.0)
            elif has_los_enemy and me.ammo >= 3 and aim_err_now > 0.35:
                aim_w = clamp(aim_priority * 2.15, 95.0, 400.0)
            else:
                aim_w = clamp(aim_priority * 1.75, 45.0, 320.0)
            if laser_lock_boost:
                aim_w *= 1.85
            elif ready_to_snap:
                aim_w *= 1.40
            if obs.final_showdown:
                aim_w *= 1.35
        else:
            aim_step_w = ()
            start_aim_err = 0.0
            aim_w = 0.0

        for m1, t1, m2, t2, sw, track_ang, track_after_sw in candidates:
            x, y, ang, spd = mx, my, mang, mspd
            t_cur = 0.0
            score = 0.0
            imminent_hit = False
            lethal_hits = 0
            cand_bullet_close = False
            haz_time_acc = self.time_in_hazard
            aim_prog_acc = 0.0
            aim_lock_acc = 0.0

            for si, sdt in enumerate(step_dts):
                if track_ang is not None and (not track_after_sw or si >= sw):
                    ad = wrap_angle(track_ang - ang)
                    turn_cmd = 1 if ad > half_tick_ang else (-1 if ad < -half_tick_ang else 0)
                    move_cmd = m2 if si >= sw else m1
                    if not track_after_sw and track_ang == nav_ang:
                        move_cmd = 1 if abs(ad) < 1.05 else 0
                elif si < sw:
                    move_cmd, turn_cmd = m1, t1
                else:
                    move_cmd, turn_cmd = m2, t2

                nx, ny, nang, nspd = step_fast(
                    x, y, ang, spd, move_cmd, turn_cmd, sdt,
                    rad, f_spd, b_spd, acc, dec, t_spd, nearby_obstacles
                )

                inv_sdt = 1.0 / sdt
                pvx = (nx - x) * inv_sdt
                pvy = (ny - y) * inv_sdt
                t_next = t_cur + sdt

                # ---- A. Exact Bullet Collision & Clearance ----
                if flat_segs:
                    for fs in flat_segs:
                        ft0 = fs[4]
                        ft1 = fs[5]
                        if ft1 <= t_cur or ft0 >= t_next:
                            continue
                        if (
                            (nx < fs[9] and x < fs[9])
                            or (nx > fs[10] and x > fs[10])
                            or (ny < fs[11] and y < fs[11])
                            or (ny > fs[12] and y > fs[12])
                        ):
                            continue
                        ov0 = ft0 if ft0 > t_cur else t_cur
                        ov1 = ft1 if ft1 < t_next else t_next
                        dt_ov = ov1 - ov0
                        if dt_ov <= 1e-7:
                            continue

                        px0 = x + pvx * (ov0 - t_cur)
                        py0 = y + pvy * (ov0 - t_cur)
                        bvx, bvy = fs[2], fs[3]
                        bx0 = fs[0] + bvx * (ov0 - ft0)
                        by0 = fs[1] + bvy * (ov0 - ft0)
                        # Inlined min_dist_sq_moving_points (eliminates ~700 calls/tick!)
                        rrx = px0 - bx0
                        rry = py0 - by0
                        rvx = pvx - bvx
                        rvy = pvy - bvy
                        rvv = rvx * rvx + rvy * rvy
                        if rvv <= 1e-9:
                            tr_rel = 0.0
                            d2 = rrx * rrx + rry * rry
                        else:
                            tr_rel = -(rrx * rvx + rry * rvy) / rvv
                            if tr_rel < 0.0:
                                tr_rel = 0.0
                            elif tr_rel > dt_ov:
                                tr_rel = dt_ov
                            ddx = rrx + rvx * tr_rel
                            ddy = rry + rvy * tr_rel
                            d2 = ddx * ddx + ddy * ddy
                        if d2 >= soft_r_sq:
                            continue

                        t_at = ov0 + tr_rel
                        if fs[7] == me_id:
                            if not can_bullet_hit_target(
                                me_id, me_id, fs[6], fs[8] + t_at, sd_on, sd_grace
                            ):
                                continue

                        tx_at = px0 + pvx * tr_rel
                        ty_at = py0 + pvy * tr_rel
                        bx_at = bx0 + bvx * tr_rel
                        by_at = by0 + bvy * tr_rel
                        if int(tx_at * inv_cs) != int(bx_at * inv_cs) or int(ty_at * inv_cs) != int(by_at * inv_cs):
                            if has_wall(tx_at, ty_at, bx_at, by_at):
                                continue

                        any_bullet_close = True
                        cand_bullet_close = True
                        if d2 < hit_r_sq:
                            lethal_hits += 1
                            if t_at <= 0.26:
                                imminent_hit = True
                            score -= lethal_base / (0.22 + t_at)
                        else:
                            margin = soft_r - math.sqrt(d2)
                            score -= (margin * margin) * (soft_w / (0.30 + t_at))

                # ---- B. Charging Enemy Laser Check (Exact Interpolated Fire Time + Escape Gradient) ----
                if laser_threats:
                    for lt in laser_threats:
                        ft = lt.fire_time
                        if (t_cur < ft <= t_next + 1e-6) or (si == 0 and ft <= t_next + 1e-6):
                            dt_f = clamp(ft - t_cur, 0.0, sdt)
                            lx = x + pvx * dt_f
                            ly = y + pvy * dt_f
                            min_ld2 = 1e18
                            for seg in lt.segments:
                                d2, frac = min_dist_sq_point_segment(
                                    lx, ly, seg.x0, seg.y0, seg.x1, seg.y1
                                )
                                if d2 < min_ld2 and d2 < 961.0:
                                    qx = seg.x0 + frac * (seg.x1 - seg.x0)
                                    qy = seg.y0 + frac * (seg.y1 - seg.y0)
                                    if not has_wall(lx, ly, qx, qy):
                                        min_ld2 = d2
                            if min_ld2 < 961.0:
                                ld = math.sqrt(min_ld2)
                                if ld < rad + 1.8:
                                    lethal_hits += 1
                                    if ft <= max(0.26, p.laser_charge_duration + 0.05):
                                        imminent_hit = True
                                    score -= 300000.0 if has_shield else 1500000.0
                                if ld < 30.0:
                                    score -= ((30.0 - ld) ** 2) * 1400.0

                # ---- C. Poison Hazard & Expiring Warning Tracking ----
                if hazard_cids or has_urgent_warn:
                    cid_now = arena.pos_to_cid(nx, ny)
                    if cid_now in hazard_cids:
                        haz_time_acc += sdt
                        if haz_time_acc >= poison_lim:
                            lethal_hits += 1
                            score -= 1100000.0
                        else:
                            score -= 7500.0 * sdt * (1.0 + 4.5 * haz_time_acc)
                    elif has_urgent_warn and cid_now in warn_cids:
                        wc_c, wc_r = arena.cid_to_cell(cid_now)
                        tl_now = self._warn_time_left(wc_c, wc_r, elapsed_now)
                        if tl_now <= 0.65:
                            haz_time_acc += sdt * 0.85
                            score -= 22000.0 * sdt
                        elif tl_now <= 2.4:
                            haz_time_acc = 0.0
                            score -= (7000.0 / max(0.35, tl_now)) * sdt
                        else:
                            haz_time_acc = 0.0
                    else:
                        haz_time_acc = 0.0

                x, y, ang, spd = nx, ny, nang, nspd
                t_cur = t_next

                if track_aim_prog:
                    cur_aerr = abs(wrap_angle(aim_angle - ang))  # type: ignore[operator]
                    wt = aim_step_w[si]
                    aim_prog_acc += wt * (start_aim_err - cur_aerr)
                    if cur_aerr < 0.11:
                        aim_lock_acc += wt

                # Fast early-abort on already-doomed trajectories when a clean candidate exists
                if lethal_hits >= 2 and min_imminent_hits == 0:
                    break

            # ---- D. Continuous Post-Horizon Dwell Check (0.55s extra, NO CLIFF!) ----
            if dwell_extra > 0.0 and flat_segs and lethal_hits < 2:
                t_end_dwell = t_cur + dwell_extra
                for fs in flat_segs:
                    ft0 = fs[4]
                    ft1 = fs[5]
                    if ft1 <= t_cur or ft0 >= t_end_dwell:
                        continue
                    if x < fs[9] or x > fs[10] or y < fs[11] or y > fs[12]:
                        continue
                    ov0 = ft0 if ft0 > t_cur else t_cur
                    ov1 = ft1 if ft1 < t_end_dwell else t_end_dwell
                    dt_ov = ov1 - ov0
                    if dt_ov <= 1e-7:
                        continue
                    bvx, bvy = fs[2], fs[3]
                    bx0 = fs[0] + bvx * (ov0 - ft0)
                    by0 = fs[1] + bvy * (ov0 - ft0)
                    bx1 = bx0 + bvx * dt_ov
                    by1 = by0 + bvy * dt_ov
                    d2, frac = min_dist_sq_point_segment(x, y, bx0, by0, bx1, by1)
                    if d2 < hit_r_sq:
                        t_at = ov0 + frac * dt_ov
                        if fs[7] == me_id and not can_bullet_hit_target(
                            me_id, me_id, fs[6], fs[8] + t_at, sd_on, sd_grace
                        ):
                            continue
                        qx = bx0 + frac * (bx1 - bx0)
                        qy = by0 + frac * (by1 - by0)
                        if int(x * inv_cs) != int(qx * inv_cs) or int(y * inv_cs) != int(qy * inv_cs):
                            if has_wall(x, y, qx, qy):
                                continue
                        score -= (lethal_base * dwell_mult) / (0.35 + t_at)

            # ---- E. Perpendicular Bullet-Line Clearance (forces sidestep off oncoming axis!) ----
            if oncoming_rays:
                for ox, oy, bux, buy in oncoming_rays:
                    perp_end = abs((x - ox) * buy - (y - oy) * bux)
                    score += min(36.0, perp_end) * oncoming_w

            # ---- F. Full-Speed Forward Navigation & Strategic Scoring ----
            new_nav_dist = math.hypot(nav_target[0] - x, nav_target[1] - y)
            nav_gain = nav_dist - new_nav_dist
            nav_weight = 5.4 + urgency_evac * 9.5
            score += nav_gain * nav_weight

            if nav_dist > 28.0:
                end_nav_ang = math.atan2(nav_target[1] - y, nav_target[0] - x)
                end_fwd_err = abs(wrap_angle(end_nav_ang - ang))
                if not in_transit:
                    # Combat proximity / micro-step: allow free backpedaling while aiming!
                    end_rev_err = abs(wrap_angle(end_nav_ang + math.pi - ang))
                    align_err = min(end_fwd_err, end_rev_err + 0.42)
                    score -= align_err * (26.0 + urgency_evac * 45.0)
                else:
                    # Safe multi-cell transit: break reverse-crawl local minimum -> 150 px/s forward!
                    score -= end_fwd_err * (95.0 + urgency_evac * 65.0)
                    if spd > 60.0 and end_fwd_err < 0.75:
                        score += 45.0
                    elif m1 < 0 and not cand_bullet_close:
                        score -= 185.0

            end_cid = arena.pos_to_cid(x, y)
            if self._dist_to_safe and (my_cid in self._warn_cids or my_cid in hazard_cids):
                score += (self._dist_to_safe[my_cid] - self._dist_to_safe[end_cid]) * (
                    140.0 + urgency_evac * 200.0
                )

            # Anti-Wall-Pin & Concave Corner-Trap Avoidance
            wc, near_sides = arena.wall_clearance_and_walls(x, y, 25.0)
            if wc < 27.0:
                w_mult = 7.2 if near_enemies else 1.8
                score -= ((27.0 - wc) ** 2) * w_mult
                if wc < 18.0 and near_enemies:
                    score -= 700.0
            if start_wc < 22.0 and wc > start_wc:
                score += (wc - start_wc) * (42.0 if near_enemies else 24.0)
            if near_sides >= 2:
                score -= 780.0 if near_enemies else 300.0

            # Progressive Time-Weighted Combat Aim Alignment (NEVER procrastinates turning!)
            if track_aim_prog:
                end_err = abs(wrap_angle(aim_angle - ang))  # type: ignore[operator]
                score += (aim_prog_acc * 1.10 + (start_aim_err - end_err) * 0.25) * aim_w
                score += aim_lock_acc * (aim_w * 0.85)
                if end_err < 0.11:
                    score += aim_w * 0.22

            # Optimal 1-HP Dynamic Spacing:
            # - Predator Execution Mode (isolated prey + loaded): press at 150px/s down to 72px
            #   against kiters/strafers, or hold 185px counter-blitz against corridor rushers!
            # - Multi-enemy / Low-ammo / Shielded foe: full defensive 205-235px kiting & cover.
            if near_enemies:
                aiming_live = aim_angle is not None and not aim_is_preaim and me.ammo >= 2
                perp_w = 0.9 if predator_mode else (3.2 if aiming_live else 6.0)
                for ne_idx, (
                    ex, ey, eux, euy, start_ed, aiming_at_me, behind_me,
                    los0, is_rushing, e_back_turned, _e_dang, e_empty, e_ready
                ) in enumerate(near_enemies):
                    end_ed = math.hypot(x - ex, y - ey)
                    los_broken = has_wall(x, y, ex, ey)
                    if los_broken:
                        if los0:
                            iso_empty = e_empty and second_enemy_d > 320.0
                            if low_ammo:
                                score += 270.0
                            elif want_cover and not iso_empty:
                                score += 165.0
                            elif aiming_at_me and not has_shield and not predator_mode and not iso_empty:
                                score += 60.0
                        if not has_shield and not has_shotgun and end_ed < 115.0:
                            score -= (115.0 - end_ed) * 2.0
                    else:
                        if not has_shield:
                            if not e_empty:
                                rx = x - ex
                                ry = y - ey
                                proj = rx * eux + ry * euy
                                if 15.0 < proj < 440.0:
                                    perp = abs(rx * euy - ry * eux)
                                    if perp < 36.0:
                                        closeness = 400.0 / max(100.0, end_ed)
                                        eff_pw = max(perp_w, 2.2) if (e_ready and aiming_at_me) else perp_w
                                        score -= (36.0 - perp) * eff_pw * closeness

                            if not has_shotgun:
                                if (
                                    e_empty
                                    and me.ammo >= 2
                                    and not low_ammo
                                    and ne_idx == 0
                                    and second_enemy_d > 360.0
                                    and len(flat_segs) <= 6
                                    and not _e_dang
                                    and going_for_powerup_dist > 260.0
                                ):
                                    kite_floor = 88.0
                                    rush_mult = 2.6
                                    if end_ed > 95.0 and end_ed < start_ed:
                                        score += (start_ed - end_ed) * 4.8
                                elif predator_mode and ne_idx == 0:
                                    if is_rushing:
                                        kite_floor = 185.0
                                        rush_mult = 5.2
                                    else:
                                        kite_floor = 72.0
                                        rush_mult = 3.0
                                        if end_ed > 92.0 and end_ed < start_ed:
                                            score += (start_ed - end_ed) * 4.8
                                elif e_back_turned and me.ammo >= 3 and not low_ammo and not is_rushing:
                                    kite_floor = 145.0
                                    rush_mult = 2.6
                                elif is_rushing or me.ammo <= 2:
                                    kite_floor = 235.0
                                    rush_mult = 5.4
                                elif me.ammo >= 4:
                                    kite_floor = 205.0
                                    rush_mult = 4.2 if (aiming_at_me or end_ed < 155.0) else 2.6
                                else:
                                    kite_floor = 225.0
                                    rush_mult = 4.5 if aiming_at_me else 2.8

                                # Do NOT push backward into a wall when already near/pinned at wall!
                                if end_ed < kite_floor and not (start_wc < 26.0 and (wc < start_wc - 1.0 or wc < 17.5)):
                                    score -= (kite_floor - end_ed) * rush_mult
                                    if end_ed > start_ed:
                                        score += (end_ed - start_ed) * 6.0
                                    elif end_ed < kite_floor - 20.0:
                                        score -= (start_ed - end_ed) * 6.0

                            if behind_me and end_ed < start_ed and end_ed < 280.0:
                                score -= (start_ed - end_ed) * 6.5

                            if low_ammo and end_ed > start_ed:
                                score += (end_ed - start_ed) * 5.5

            if nearby_obstacles:
                for ob in nearby_obstacles:
                    od = math.hypot(x - ob.x, y - ob.y)
                    if od < rad * 2.0 + 14.0:
                        score -= (rad * 2.0 + 14.0 - od) * 20.0

            moved_dist = math.hypot(x - mx, y - my)
            if m1 != 0 and moved_dist < 8.0 and not cand_bullet_close:
                score -= 220.0 if start_wc < 18.0 else 28.0
            # Anti-sitting-duck: keep active combat momentum instead of freezing at spd=0!
            if near_enemies and moved_dist < 14.0 and not ready_to_snap and not laser_lock_boost and not cand_bullet_close:
                score -= 42.0
            # Anti-stagnation: keep kiting/escaping against true rushers (never freeze in place!)
            if has_rusher and moved_dist < 22.0 and not ready_to_snap and not cand_bullet_close:
                score -= 110.0

            if m1 == self.prev_move:
                score += 4.0
            if t1 == self.prev_turn:
                score += 16.0

            hits_flag = 1 if imminent_hit else 0
            if hits_flag < min_imminent_hits:
                min_imminent_hits = hits_flag

            if has_threats and flat_segs:
                s1_key = (m1, t1)
                prev_s1 = best_s1_by_key.get(s1_key)
                if prev_s1 is None or score > prev_s1[0]:
                    best_s1_by_key[s1_key] = (score, m1, t1, x, y, ang, spd, t_cur, haz_time_acc)

            if score > best_score:
                best_score = score
                best_first_move = m1
                best_first_turn = t1

        # ---- Stage-2 Deduplicated Closed-Loop Escape Verification (0.45s -> 0.87s) ----
        if has_threats and flat_segs and len(best_s1_by_key) >= 2:
            stage1_ranked = sorted(best_s1_by_key.values(), key=lambda item: item[0], reverse=True)
            s2_segs = [fs for fs in flat_segs if fs[5] > 0.42 and fs[4] < 0.88]
            if s2_segs:
                s2_branches = ((1, 0), (-1, 0), (1, -1), (1, 1), (-1, -1), (-1, 1), (0, 0))
                s2_dt = p.dt * 5.0  # 0.083s x 5 = 0.417s finer closed-loop escape window
                inv_s2_dt = 1.0 / s2_dt
                trap_pen = 85000.0 if has_shield else 420000.0
                best_s2_score = -1e18
                for s1_sc, m1, t1, sx, sy, sang, sspd, t0_s2, haz0 in stage1_ranked[:6]:
                    min_b_hits = 99
                    clean_cnt = 0
                    for bm, bt in s2_branches:
                        bx, by, bang, bspd = sx, sy, sang, sspd
                        bt_cur = t0_s2
                        bhaz = haz0
                        bhits = 0
                        for _ in range(5):
                            bnx, bny, bnang, bnspd = step_fast(
                                bx, by, bang, bspd, bm, bt, s2_dt,
                                rad, f_spd, b_spd, acc, dec, t_spd, ()
                            )
                            bpvx = (bnx - bx) * inv_s2_dt
                            bpvy = (bny - by) * inv_s2_dt
                            bt_next = bt_cur + s2_dt
                            for fs in s2_segs:
                                ft0 = fs[4]
                                ft1 = fs[5]
                                if ft1 <= bt_cur or ft0 >= bt_next:
                                    continue
                                if (
                                    (bnx < fs[9] and bx < fs[9])
                                    or (bnx > fs[10] and bx > fs[10])
                                    or (bny < fs[11] and by < fs[11])
                                    or (bny > fs[12] and by > fs[12])
                                ):
                                    continue
                                ov0 = ft0 if ft0 > bt_cur else bt_cur
                                ov1 = ft1 if ft1 < bt_next else bt_next
                                dt_ov = ov1 - ov0
                                if dt_ov <= 1e-7:
                                    continue
                                px0 = bx + bpvx * (ov0 - bt_cur)
                                py0 = by + bpvy * (ov0 - bt_cur)
                                bvx, bvy = fs[2], fs[3]
                                bx0 = fs[0] + bvx * (ov0 - ft0)
                                by0 = fs[1] + bvy * (ov0 - ft0)
                                rrx = px0 - bx0
                                rry = py0 - by0
                                rvx = bpvx - bvx
                                rvy = bpvy - bvy
                                rvv = rvx * rvx + rvy * rvy
                                if rvv <= 1e-9:
                                    tr_rel = 0.0
                                    d2 = rrx * rrx + rry * rry
                                else:
                                    tr_rel = -(rrx * rvx + rry * rvy) / rvv
                                    if tr_rel < 0.0:
                                        tr_rel = 0.0
                                    elif tr_rel > dt_ov:
                                        tr_rel = dt_ov
                                    ddx = rrx + rvx * tr_rel
                                    ddy = rry + rvy * tr_rel
                                    d2 = ddx * ddx + ddy * ddy
                                if d2 < hit_r_sq:
                                    t_at = ov0 + tr_rel
                                    if fs[7] == me_id and not can_bullet_hit_target(
                                        me_id, me_id, fs[6], fs[8] + t_at, sd_on, sd_grace
                                    ):
                                        continue
                                    tx_at = px0 + bpvx * tr_rel
                                    ty_at = py0 + bpvy * tr_rel
                                    bx_at = bx0 + bvx * tr_rel
                                    by_at = by0 + bvy * tr_rel
                                    if int(tx_at * inv_cs) != int(bx_at * inv_cs) or int(ty_at * inv_cs) != int(by_at * inv_cs):
                                        if has_wall(tx_at, ty_at, bx_at, by_at):
                                            continue
                                    bhits += 1
                                    break
                            if bhits > 0:
                                break
                            if hazard_cids:
                                if arena.pos_to_cid(bnx, bny) in hazard_cids:
                                    bhaz += s2_dt
                                    if bhaz >= poison_lim:
                                        bhits += 1
                                        break
                                else:
                                    bhaz = 0.0
                            bx, by, bang, bspd = bnx, bny, bnang, bnspd
                            bt_cur = bt_next
                        if bhits < min_b_hits:
                            min_b_hits = bhits
                        if bhits == 0:
                            clean_cnt += 1
                    adj_sc = s1_sc - min_b_hits * trap_pen + clean_cnt * 10.0
                    if adj_sc > best_s2_score:
                        best_s2_score = adj_sc
                        best_first_move = m1
                        best_first_turn = t1

        return (
            best_first_move,
            best_first_turn,
            min_imminent_hits > 0,
            any_bullet_close,
        )
